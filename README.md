# 지표로 읽는 경제·과학기술

매일 자동으로 갱신되는 개인용 페이지입니다. 설정은 `config.yml` 하나로 합니다.

## 올리는 방법
1. GitHub에서 새 저장소를 만듭니다(무료 Pages는 공개 저장소만 가능).
2. 이 폴더의 파일을 폴더 구조 그대로 올립니다. `.github` 폴더도 포함하세요.
3. 저장소 Settings > Pages > Source를 **GitHub Actions**로 바꿉니다.
4. (지표용, 무료) FRED 키(fred.stlouisfed.org)와 한국은행 ECOS 키(ecos.bok.or.kr)를 발급받아
   Settings > Secrets and variables > Actions에 `FRED_KEY`, `ECOS_KEY`로 등록합니다. 없으면 지표 영역만 비어 있습니다.
5. Actions 탭 > build > Run workflow. 끝나면 Settings > Pages에 접속 주소가 나옵니다.

## 고치는 곳
- 출처 추가·삭제, 제외 단어, 지표 목록: `config.yml`
- 실행 로그의 "경고" 줄은 가져오지 못한 피드/지표입니다. 주소를 확인해 고치세요.

## 선택: 번역 품질
Anthropic API 키가 있으면 Secrets에 `ANTHROPIC_KEY`로 등록하세요. 없으면 무료 번역기를 씁니다.
