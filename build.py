import datetime as dt
import json
import os
import re
import time
from calendar import timegm
from collections import defaultdict
from html import unescape
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import requests
import yaml


with open("config.yml", encoding="utf-8") as f:
    cfg = yaml.safe_load(f)

F = cfg["filters"]
NOW = time.time()
STATUS = []
TIER_ORDER = {"primary": 0, "wire": 1, "specialist": 2}
TIER_WEIGHT = {"primary": 8, "wire": 4, "specialist": 1}
TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ocid", "ref", "source"}


def plain_text(value):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", value or ""))).strip()


def normalize_url(url):
    """Remove common tracking parameters so the same story deduplicates across feeds."""
    try:
        parts = urlsplit(url.strip())
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                 if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_")]
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"),
                           urlencode(query, doseq=True), ""))
    except Exception:
        return url.strip()


def normalize_title(title):
    title = re.sub(r"\s+-\s+[^-]+$", "", title.strip())
    return re.sub(r"[^0-9a-z가-힣]+", "", title.lower())


def excluded(title, link):
    title_l, link_l = title.lower(), link.lower()
    return (any(str(x).lower() in title_l for x in F.get("exclude_title", []))
            or any(str(x).lower() in link_l for x in F.get("exclude_url", [])))


def evidence_score(article):
    text = (article["title"] + " " + article["summary"]).lower()
    terms = {str(term).lower() for term in F.get("priority_terms", [])}
    hits = sum(1 for term in terms if term and term in text)
    has_number = bool(re.search(r"\d+(?:[,.]\d+)?\s*(?:%|퍼센트|조|억|만|명|건|배|년|개월)", text))
    return min(hits, 8) + (3 if has_number else 0)


TITLE_STOPWORDS = {
    "a", "an", "the", "and", "or", "to", "of", "in", "on", "for", "with", "as",
    "at", "by", "from", "after", "over", "into", "is", "are", "was", "will",
    "new", "says", "say", "how", "why", "what", "this", "that",
    "속보", "단독", "오늘", "내일", "이번", "관련", "대한", "위한", "공개",
    "밝혀", "발표", "한다", "했다", "된다", "늘어", "줄어",
}


def title_tokens(title):
    return {token for token in re.findall(r"[a-z0-9]+|[가-힣]+", title.lower())
            if len(token) > 1 and token not in TITLE_STOPWORDS}


def near_duplicate(left, right):
    if abs(left["ts"] - right["ts"]) > 4 * 86400:
        return False
    a, b = title_tokens(left["title"]), title_tokens(right["title"])
    if len(a) < 3 or len(b) < 3:
        return normalize_title(left["title"]) == normalize_title(right["title"])
    overlap = len(a & b)
    return overlap >= 3 and overlap / min(len(a), len(b)) >= 0.72


def balanced_articles(candidates, max_per_cat, max_per_publisher):
    """Pick strong recent stories while limiting publisher dominance and event duplicates."""
    groups = defaultdict(list)
    for article in candidates:
        groups[article["publisher"]].append(article)
    for items in groups.values():
        items.sort(key=lambda a: (a["quality"], a["ts"]), reverse=True)
    publishers = sorted(
        groups,
        key=lambda p: (min(TIER_ORDER.get(a["tier"], 99) for a in groups[p]), p),
    )

    selected, positions = [], {p: 0 for p in publishers}
    counts = {p: 0 for p in publishers}
    seen_urls, seen_titles = set(), set()
    while len(selected) < max_per_cat:
        added = False
        for publisher in publishers:
            if counts[publisher] >= max_per_publisher:
                continue
            items = groups[publisher]
            while positions[publisher] < len(items):
                article = items[positions[publisher]]
                positions[publisher] += 1
                url_key = (article["cat"], normalize_url(article["url"]))
                title_key = (article["cat"], normalize_title(article["title"]))
                if (url_key in seen_urls or title_key in seen_titles
                        or any(near_duplicate(article, chosen) for chosen in selected)):
                    continue
                seen_urls.add(url_key)
                seen_titles.add(title_key)
                selected.append(article)
                counts[publisher] += 1
                article["status"]["kept"] += 1
                added = True
                break
        if not added:
            break
    return selected


def articles():
    by_cat = defaultdict(list)
    for source in cfg["sources"]:
        status = {"name": source["name"], "cat": source["cat"], "got": 0, "eligible": 0,
                  "kept": 0, "http": None, "err": ""}
        STATUS.append(status)
        try:
            response = requests.get(source["url"], timeout=25, headers={"User-Agent": "econ-board/2.0"})
            status["http"] = response.status_code
            response.raise_for_status()
            feed = feedparser.parse(response.content)
            status["got"] = len(feed.entries)
            if not feed.entries:
                status["err"] = str(getattr(feed, "bozo_exception", "피드에 항목이 없습니다."))[:120]
                print("경고: 기사 없음 ->", source["name"], source["url"], status["err"])
                continue
        except Exception as exc:
            status["err"] = str(exc)[:120]
            print("경고: 피드 수집 실패 ->", source["name"], source["url"], status["err"])
            continue

        for entry in feed.entries:
            title = plain_text(entry.get("title", ""))
            link = entry.get("link", "").strip()
            if source.get("gnews"):
                title = re.sub(r"\s+-\s+[^-]+$", "", title)
            published = entry.get("published_parsed") or entry.get("updated_parsed")
            if not title or not link or not published or excluded(title, link):
                continue

            timestamp = timegm(published)
            if timestamp > NOW + 86400 or NOW - timestamp > F.get("max_age_days", 14) * 86400:
                continue

            summary = plain_text(entry.get("summary", ""))
            text = (title + " " + summary).lower()
            if source.get("only") and not any(str(word).lower() in text for word in source["only"]):
                continue
            status["eligible"] += 1
            by_cat[source["cat"]].append({
                "title": title,
                "url": link,
                "src": source["name"],
                "publisher": source.get("publisher", source["name"].lower()),
                "tier": source.get("tier", "specialist"),
                "cat": source["cat"],
                "summary": summary,
                "ts": timestamp,
                "quality": TIER_WEIGHT.get(source.get("tier"), 0) + evidence_score({"title": title, "summary": summary}),
                "status": status,
            })

    result = {}
    for category, candidates in by_cat.items():
        result[category] = balanced_articles(
            candidates,
            max_per_cat=F.get("max_per_cat", 40),
            max_per_publisher=F.get("max_per_publisher", 6),
        )
        for article in result[category]:
            article.pop("publisher", None)
            article.pop("cat", None)
            article.pop("summary", None)
            article.pop("quality", None)
            article.pop("status", None)
    return result


def series(indicator):
    key = os.environ.get(indicator["src"].upper() + "_KEY")
    if not key:
        return None
    if indicator["src"] == "fred":
        response = requests.get(
            "https://api.stlouisfed.org/fred/series/observations",
            timeout=30,
            params={"series_id": indicator["id"], "api_key": key, "file_type": "json",
                    "observation_start": "2005-01-01"},
        )
        response.raise_for_status()
        observations = response.json()["observations"]
        return [(item["date"][:7], float(item["value"])) for item in observations if item["value"] != "."]
    url = (f'https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/2000/'
           f'{indicator["stat"]}/M/200501/{dt.date.today():%Y%m}/{indicator["item"]}')
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    rows = response.json()["StatisticSearch"]["row"]
    return [(row["TIME"][:4] + "-" + row["TIME"][4:6], float(row["DATA_VALUE"])) for row in rows]


def indicator(item):
    points = series(item)
    if not points:
        return None
    dates, values, per_year = [x[0] for x in points], [x[1] for x in points], item["ppy"]
    if item.get("yoy"):
        values = [(values[i] / values[i - per_year] - 1) * 100 for i in range(per_year, len(values))]
        dates = dates[per_year:]
    if len(values) < per_year + 2:
        return None
    window = values[-10 * per_year:]
    return {"name": item["name"], "region": item["region"], "unit": item["unit"], "date": dates[-1],
            "now": values[-1], "prev": values[-2], "yearAgo": values[-1 - per_year],
            "pct": 100 * sum(value <= values[-1] for value in window) / len(window),
            "min": min(window), "max": max(window)}


data = {"articles": articles(), "indicators": [], "status": STATUS,
        "updated": dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M")}

for item in cfg["indicators"]:
    try:
        value = indicator(item)
        if value:
            data["indicators"].append(value)
    except Exception as exc:
        print("경고: 지표 실패 ->", item["name"], exc)


def is_korean_translation(original, translated):
    if not isinstance(translated, str):
        return False
    translated = translated.strip()
    if not translated or translated == original.strip():
        return False
    return bool(re.search(r"[가-힣]", translated))


def ko_batch(titles):
    """Translate a small batch, preserving positions and rejecting untranslated results."""
    results = [None] * len(titles)
    key = os.environ.get("ANTHROPIC_KEY")
    if key:
        try:
            prompt = ("다음 영어 기사 제목을 자연스러운 한국어 뉴스 제목으로 번역하세요. "
                      "고유명사는 통용되는 표기를 쓰고 입력과 같은 개수의 JSON 문자열 배열만 출력하세요.\n"
                      + json.dumps(titles, ensure_ascii=False))
            response = requests.post(
                "https://api.anthropic.com/v1/messages", timeout=120,
                headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                json={"model": "claude-haiku-5-5", "max_tokens": 4000,
                      "messages": [{"role": "user", "content": prompt}]},
            )
            response.raise_for_status()
            raw = response.json()["content"][0]["text"]
            match = re.search(r"\[.*\]", raw, re.S)
            translated = json.loads(match.group(0)) if match else []
            if isinstance(translated, list) and len(translated) == len(titles):
                results = [t if is_korean_translation(o, t) else None
                           for o, t in zip(titles, translated)]
        except Exception as exc:
            print("경고: Claude 번역 실패 ->", exc)

    missing = [i for i, value in enumerate(results) if value is None]
    if missing:
        try:
            from deep_translator import GoogleTranslator
            for offset in range(0, len(missing), 5):
                indexes = missing[offset:offset + 5]
                originals = [titles[i] for i in indexes]
                try:
                    batch = GoogleTranslator(source="en", target="ko").translate_batch(originals)
                    if not isinstance(batch, list) or len(batch) != len(indexes):
                        batch = [None] * len(indexes)
                    for i, original, translated in zip(indexes, originals, batch):
                        if is_korean_translation(original, translated):
                            results[i] = translated.strip()
                except Exception as exc:
                    print("경고: Google 번역 묶음 실패 ->", exc)
        except Exception as exc:
            print("경고: Google 번역 준비 실패 ->", exc)

    missing = [i for i, value in enumerate(results) if value is None]
    if missing:
        try:
            from deep_translator import MyMemoryTranslator
            translator = MyMemoryTranslator(source="en-US", target="ko-KR")
            for i in missing:
                try:
                    translated = translator.translate(titles[i])
                    if is_korean_translation(titles[i], translated):
                        results[i] = translated.strip()
                except Exception as exc:
                    print("경고: 제목별 보조 번역 실패 ->", exc)
        except Exception as exc:
            print("경고: 보조 번역 준비 실패 ->", exc)

    failed = sum(value is None for value in results)
    if failed:
        print(f"경고: 한국어 번역에 실패한 영어 제목 {failed}건")
    return results


for category, category_articles in data["articles"].items():
    english = [article for article in category_articles
               if not re.search(r"[가-힣]", article["title"])]
    for offset in range(0, len(english), 5):
        chunk = english[offset:offset + 5]
        translations = ko_batch([article["title"] for article in chunk])
        for article, translated in zip(chunk, translations):
            if is_korean_translation(article["title"], translated):
                article["orig"], article["title"] = article["title"], translated.strip()

os.makedirs("site", exist_ok=True)
with open("template.html", encoding="utf-8") as f:
    html = f.read().replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
with open("site/index.html", "w", encoding="utf-8") as f:
    f.write(html)

print("완료:", {category: len(items) for category, items in data["articles"].items()},
      "지표", len(data["indicators"]))
