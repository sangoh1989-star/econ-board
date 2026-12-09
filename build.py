import os, json, time, datetime as dt
from calendar import timegm
import feedparser, requests, yaml
from urllib.parse import quote

cfg = yaml.safe_load(open("config.yml", encoding="utf-8"))
F, now = cfg["filters"], time.time()

def articles():
    out, seen = {}, set()
    for s in cfg["sources"]:
        feed = feedparser.parse(quote(s["url"], safe=":/?&=+()%@"), agent="econ-board/1.0")
        if not feed.entries:
            print("경고: 가져오지 못함 ->", s["name"], s["url"]); continue
        cnt = 0
        for e in feed.entries:
            title, link = e.get("title", "").strip(), e.get("link", "")
            if s.get("gnews"): title = title.rsplit(" - ", 1)[0]
            ts = e.get("published_parsed") or e.get("updated_parsed")
            if not (title and link and ts) or link in seen: continue
            t = timegm(ts)
            if now - t > F["max_age_days"] * 86400: continue
            low = title.lower()
            if any(x.lower() in low for x in F["exclude_title"]) or any(x in link for x in F["exclude_url"]): continue
            text = low + " " + e.get("summary", "").lower()
            if s["cat"] in F["keyword_cats"] and s["tier"] != "primary" and not any(k.lower() in text for k in F["include_any"]): continue
            seen.add(link)
            out.setdefault(s["cat"], []).append(dict(title=title, url=link, src=s["name"], tier=s["tier"], ts=t))
            cnt += 1
            if cnt >= F.get("max_per_src", 99): break
    return {c: sorted(v, key=lambda a: -a["ts"])[:F["max_per_cat"]] for c, v in out.items()}

def series(i):
    k = os.environ.get(i["src"].upper() + "_KEY")
    if not k: return None
    if i["src"] == "fred":
        r = requests.get("https://api.stlouisfed.org/fred/series/observations", timeout=30,
            params=dict(series_id=i["id"], api_key=k, file_type="json", observation_start="2005-01-01")).json()
        return [(o["date"][:7], float(o["value"])) for o in r["observations"] if o["value"] != "."]
    u = f'https://ecos.bok.or.kr/api/StatisticSearch/{k}/json/kr/1/2000/{i["stat"]}/M/200501/{dt.date.today():%Y%m}/{i["item"]}'
    rows = requests.get(u, timeout=30).json()["StatisticSearch"]["row"]
    return [(r["TIME"][:4] + "-" + r["TIME"][4:6], float(r["DATA_VALUE"])) for r in rows]

def indicator(i):
    s = series(i)
    if not s: return None
    d, v, n = [x[0] for x in s], [x[1] for x in s], i["ppy"]
    if i.get("yoy"):
        v = [(v[j] / v[j - n] - 1) * 100 for j in range(n, len(v))]; d = d[n:]
    w = v[-10 * n:]
    return dict(name=i["name"], region=i["region"], unit=i["unit"], date=d[-1], now=v[-1], prev=v[-2], yearAgo=v[-1 - n],
                pct=100 * sum(x <= v[-1] for x in w) / len(w), min=min(w), max=max(w))

data = dict(articles=articles(), indicators=[],
            updated=dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M"))
for i in cfg["indicators"]:
    try:
        r = indicator(i)
        if r: data["indicators"].append(r)
    except Exception as e:
        print("경고: 지표 실패 ->", i["name"], e)

os.makedirs("site", exist_ok=True)
html = open("template.html", encoding="utf-8").read().replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
open("site/index.html", "w", encoding="utf-8").write(html)
print("완료:", {c: len(v) for c, v in data["articles"].items()}, "지표", len(data["indicators"]))
