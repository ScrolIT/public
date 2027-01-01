# 크롤러 실행 가이드

[`rss-list/feeds.csv`](../../rss-list/feeds.csv)에서 `status`가 `include`인 피드를 읽고, 새 기사마다 [v1 메시지](../common/README.md)를 만들어 JSON Lines로 쓴다. 로드맵 3절의 1~4단계(피드 파싱, 본문 정제, `article_id`, 중복 방지)까지이고, **SQS로 보내는 부분은 아직 없다.**

## 실행

Python 3.10 이상과 uv가 필요하다. 로컬 실행과 테스트는 `uv.lock`에 고정한 의존성을 사용한다.
Lambda 이미지는 `requirements.txt`와 `requirements-lambda.txt`로 설치하므로, 공통 의존성 버전을 바꿀 때는 `pyproject.toml`과 `requirements.txt`를 함께 갱신한다.

```bash
cd summary-pipeline/crawler

# 피드 2개만, 피드당 최신 2건, 화면에 출력. 이미 본 기사 기록(seen.db)을 쓰지 않는다
uv run --locked python -m scrolit_crawler --only gitlab --only "hugging face" --max-per-feed 2 --no-seen

# 전체 피드, 결과를 파일로. 처리 과정은 -v로 본다
uv run --locked python -m scrolit_crawler --out out/messages.jsonl -v

# 테스트 (배포 워크플로와 같은 Python 버전)
uv run --locked --python 3.13 python -m pytest -q
```

| 옵션 | 기본값 | 내용 |
| --- | --- | --- |
| `--feeds` | `rss-list/feeds.csv` | 피드 목록 |
| `--only NAME` | 전체 | `site_name`에 NAME이 들어간 피드만 (여러 번 쓸 수 있고 대소문자 무시) |
| `--max-per-feed` | 3 | 피드마다 확인할 최신 항목 수 |
| `--out` | stdout | 메시지를 쓸 파일 |
| `--seen-db` | `./seen.db` | 이미 낸 기사 및 실패·포기 기사 기록 |
| `--no-seen` | | 기록을 읽지도 쓰지도 않는다. 시험 실행용 |
| `--max-fail-attempts` | 3 | 기사당 최대 실패 시도 횟수. 이 횟수만큼 `teaser_only`·`too_short`로 실패하면 포기 상태로 기록해 이후 건너뛴다. `0`이면 제한 없음 |
| `--workers` | 8 | 동시에 처리하는 피드 수 |

마지막 줄에 피드 수와 결과 집계가 stderr로 나온다.

```
feeds=66 emitted=118 {'feed_error': 3, 'from_feed': 71, 'from_page': 47, 'too_short': 7}
```

### 집계 키

로컬 실행과 Lambda가 같은 키를 쓴다. 0건인 키는 출력에 나오지 않는다. 수집 단계 키는 피드마다 `crawl_feed()`가 세고(`cli.py`), 전송 단계 키는 Lambda의 `run()`이 센다(`lambda_handler.py`). 로컬 실행은 큐로 보내지 않으므로 전송 단계 키가 없다.

**수집 단계: 피드**

| 키 | 뜻 |
| --- | --- |
| `feed_error` | 피드를 쓸 수 없었다. 받지 못했거나(HTTP 오류, robots.txt 금지, 타임아웃 등), 받았지만 항목이 하나도 없거나 파싱에 실패했다. 그 피드는 건너뛴다 |
| `feed_blocked` | `feed_error` 중 HTTP 401·403·429·451 응답. 사이트가 이 요청을 거부했다는 뜻이지만, IP 때문인지 User-Agent 때문인지는 구분하지 못한다 |
| `stale_feed` | 피드는 받았지만 가장 최근 글이 `stale_after_days`(`sources.py`, 기본 180일)보다 오래되었다. 피드가 멈췄거나 주소가 바뀌었을 가능성이 크다. `[사이트] newest entry is N days old (날짜), ...`를 WARNING으로 남기고, 피드는 평소대로 처리한다 |

**수집 단계: 기사.** 피드의 최신 항목 하나는 아래 일곱 결과 중 **정확히 하나**로 끝난다. 예외는 아래 "번호 붙은 사진 글"로 건너뛴 항목으로, 카운터 없이 INFO 로그만 남는다.

| 키 | 뜻 |
| --- | --- |
| `skipped_no_link_or_title` | 링크나 제목이 없어 건너뛰었다 |
| `skipped_seen` | 이미 보낸 기사라 건너뛰었다. 로컬은 `seen.db`, Lambda는 DynamoDB 기록 테이블을 본다. Lambda에서는 보류한 기사도 기록에 넣으므로 여기로 센다 |
| `skipped_failed` | 이전 실행에서 최대 실패 횟수(`--max-fail-attempts` / `MAX_FAIL_ATTEMPTS`, 기본 3회)만큼 실패해 포기 상태로 기록된 기사라 본문 요청 없이 건너뛰었다 |
| `teaser_only` | 피드 본문이 1,500자 미만(티저)인데, 기사 페이지에서 그보다 긴 본문을 얻지 못해 버렸다(페이지 차단, 페이지 오류, 추출 실패 등). 티저는 부제와 첫 문단 정도라 피드 본문만으로는 메시지를 만들지 않는다. 기록 저장소를 쓸 때는 실패 횟수를 1 늘리며, 최대 횟수에 닿으면 포기(`abandoned`)로 기록한다 |
| `too_short` | 기사 페이지에서 얻은 본문이 500자 미만이라 버렸다(차단 페이지, 페이월 등). 기록 저장소를 쓸 때는 실패 횟수를 1 늘리며, 최대 횟수에 닿으면 포기(`abandoned`)로 기록한다 |
| `invalid` | 스키마 검증 실패. 나오면 크롤러 버그이므로 포기 처리하지 않는다 |
| `from_feed`, `from_page` | 메시지를 만들었다. 피드에 실린 1,500자 이상의 본문을 썼으면 `from_feed`, 기사 페이지에서 추출했으면 `from_page` |

아래 둘은 결과가 아니라 덧붙는 표시다. 위 결과와 함께 센다.

| 키 | 뜻 |
| --- | --- |
| `truncated` | `from_feed`·`from_page` 중 본문이 8만 자를 넘어 잘린 것. Lambda는 이 메시지를 DLQ로 보낸다 |
| `page_blocked` | 기사 페이지가 HTTP 401·403·429·451로 거부되었다. 기사 페이지는 피드 본문이 1,500자 미만일 때만 받으므로, 이 경우 결과는 항상 `teaser_only`가 된다. 단, 불특정 외부 프로젝트 링크를 따라가는 `Hacker News: Show HN`(`ShowHnRules`)은 WARNING 로그와 실패 횟수 기록은 남기되 `page_blocked`(및 `FetchBlocked` 메트릭)에는 합산하지 않는다 |

**전송 단계 (Lambda만)**

| 키 | 뜻 |
| --- | --- |
| `sent_main`, `sent_dlq` | 이번에 만든 메시지를 메인 큐 또는 DLQ로 보냈다 |
| `send_error` | 이번에 만든 메시지 전송이 실패했다. 실행당 최대 1이고, 그 메시지와 이후 메시지는 보류한다 |
| `held` | 이번에 만든 메시지를 보류 테이블에 넣었다(`send_error`가 난 메시지 포함) |
| `resent_main`, `resent_dlq` | 이전 실행에서 보류한 메시지를 보냈다 |
| `resend_error` | 보류 메시지 재전송이 실패했다(실행당 최대 1) |
| `still_held` | 재전송하지 못해 보류 테이블에 남은 이전 메시지 수 |

**키 사이의 관계**

- `feed_blocked` ≤ `feed_error`, `truncated` ≤ `from_feed + from_page`
- Lambda 한 번 실행에서 `from_feed + from_page` = `sent_main + sent_dlq + held`
- `held + still_held`가 0이 아니면 실행이 `MessagesHeld`로 실패한다(`LAMBDA.md`)
- 메트릭 대응: `ArticlesCollected` = `from_feed + from_page`, `ArticlesSent` = `sent_main`, `ArticlesSkippedSeen` = `skipped_seen`, `ArticlesHeld` = `held`, `FetchBlocked` = `feed_blocked + page_blocked`, `FeedErrors` = `feed_error`, `FeedsStale` = `stale_feed`

## 동작

1. **피드 읽기.** `feedparser`로 RSS/Atom을 읽는다. Atom의 `rel="alternate"` 링크 선택도 맡긴다.
2. **본문 고르기.** 아래는 일반 규칙이고, 사이트별 규칙이 있는 피드는 그 규칙을 따른다(아래 "사이트별 규칙").  피드 본문(`content:encoded`, `content`, `summary` 중 가장 긴 것)이 1,500자 이상이면 그대로 쓴다. 짧으면 티저로 보고 기사 페이지를 받아 `trafilatura`로 본문을 뽑는다. 페이지 본문이 티저보다 길 때만 그것을 쓰고, 아니면 티저만 남으므로 메시지를 만들지 않는다(`teaser_only`). 페이지 본문이 500자 미만이어도 메시지를 만들지 않는다(`too_short`).
3. **정제.** HTML 태그를 지우고 블록 사이에 빈 줄을 하나 둔다. Medium 피드 끝의 "originally published in ... on Medium" 문구는 지운다.
4. **메시지.** URL 정규화, `article_id`, UTC 시각, 8만 자 자르기는 [`common/README.md`](../common/README.md) 규칙을 따른다(`scrolit_crawler/message.py`). 만든 메시지는 내보내기 전에 JSON Schema로 검증한다.
5. **번호 붙은 사진 글 건너뛰기 (SK hynix Newsroom만).** SK hynix Newsroom은 기사와 같은 제목의 사진 글을 기사 slug 뒤에 `-<숫자>`를 붙인 주소로 따로 올린다(`sc26-ai-hpc-exhibition/` 다음 `sc26-ai-hpc-exhibition-1/`, `-2/`, ...). 사진 페이지는 제목 반복과 관련 기사 목록뿐인데도 500자를 넘어 메시지가 될 수 있다. 그래서 `news.skhynix.com`의 기사 주소가 `-<숫자>`로 끝나고, 그 꼬리를 뗀 주소가 이미 보낸 기록에 정확히 있으면 기사 페이지를 받지 않고 건너뛴다. `[사이트] numbered variant of <기사 주소>, skipping <사진 글 주소>`를 INFO로 남기고, 다음 실행부터 `skipped_seen`이 되도록 사진 글도 기록한다. 카운터는 없다. 사진 글이 기사보다 먼저 오거나 기사가 기록되지 않았으면 이 규칙으로 거르지 못한다. 이 경우는 요약 적합성 판단(#39)에서 거른다. 다른 사이트는 WordPress가 겹치는 slug에 붙이는 `-2` 같은 정상 글을 버릴 수 있어 적용하지 않는다(`sources.py`의 `SkHynixNewsroomRules`).
6. **중복 방지와 실패 포기.** 메시지를 쓰고 나면 `article_id`를 `seen` 저장소(로컬 `seen.db`, Lambda DynamoDB `scrolit-dev-crawler-seen`)에 발송 완료(`sent`)로 기록하고, 다음 실행부터 본문을 받기 전에 건너뛴다(`skipped_seen`). `teaser_only`나 `too_short`로 실패한 기사는 같은 저장소에 실패 횟수(`fail_count`)를 누적해 기록하며, 실패 도중 다음 실행에서 성공하면 발송 완료로 전환한다. 최대 시도 횟수(기본 3회)에 닿으면 포기 상태(`abandoned`)로 기록하고 다음 실행부터 본문 요청 없이 건너뛴다(`skipped_failed`). 포기 기록에는 TTL이 없다. 크롤러 규칙을 고친 뒤 포기한 기사를 다시 시도하려면 해당 `article_id` 행을 `seen.db` 또는 DynamoDB `scrolit-dev-crawler-seen`에서 삭제한다.

**사이트별 규칙.** 피드마다 다른 처리는 `crawl_feed()` 안에서 분기하지 않고 `scrolit_crawler/sources.py`에 모은다. `SourceRules`가 일반 동작이고, 사이트마다 다른 지점만 하위 클래스가 바꾼다. 바꿀 수 있는 지점은 기사 주소(`article_link`), 피드 본문 정리(`clean_feed_body`), 피드 본문을 전문으로 볼지(`feed_is_article`), 건너뛸지(`skip_reason`), 기사 페이지 차단을 `page_blocked`에 셀지(`count_page_blocked`)이다. 어느 규칙을 쓸지는 피드 주소(`rss_link`)의 호스트와 경로로 고른다(`_RULES`). `feeds.csv`의 `site_name`은 표시용이라, 이름이 바뀌어도 규칙이 조용히 꺼지지 않도록 쓰지 않는다.

| 피드 | 규칙 | 바꾸는 것 |
| --- | --- | --- |
| Hacker News: Launches (`hnrss.org/launches`) | `HnRssRules` | `<description>`에 HN 글 전체가 실려 오므로, 길이와 상관없이 피드 본문을 기사로 쓰고 `<link>`는 열지 않는다. `<link>`는 제품 홈페이지인 경우가 많고 실행 사이에 바뀌어 같은 글이 두 주소로 나갈 수 있으므로, 기사 주소는 HN 글 주소인 `<comments>`를 쓴다. 본문 끝에 hnrss가 붙이는 `Comments URL`, `Points`, `# Comments` 줄은 지운다. 500자 하한은 그대로 적용한다 |
| Hacker News: Show HN (`hnrss.org/show`) | `ShowHnRules` | `<link>`가 매번 다른 외부 개인 프로젝트 사이트를 가리키므로, 기사 페이지 HTTP 401·403·429·451은 WARNING 로그와 실패 횟수 기록에는 남기되 `page_blocked`(및 `FetchBlocked` 메트릭·알람)에는 합산하지 않는다. `hnrss.org/show` 피드 자체의 차단은 `feed_blocked`로 그대로 센다 |
| SK hynix Newsroom (`news.skhynix.com`) | `SkHynixNewsroomRules` | 위 "동작" 5번의 번호 붙은 사진 글 건너뛰기 |

**요청 예절.** User-Agent는 `Mozilla/5.0 (compatible; ScrollITCrawler/0.1; +https://scroll-it.site)`이다. 사이트마다 `robots.txt`를 확인해 `ScrollITCrawler`에 금지된 경로는 받지 않고, 같은 호스트에는 1초에 한 번만 요청한다. 응답은 5MB, 20초까지만 기다린다.

## 2026-10-25 전체 실행 결과

당시 `include`였던 66개 피드에서 피드당 2건씩 118건을 만들었다. 메시지는 모두 스키마를 통과했고, 본문 길이는 596~35,463자(중앙값 8,929자)이다. 아래 피드는 메시지가 나오지 않거나 일부만 나왔다. 하나도 나오지 않은 6개는 `feeds.csv`에서 `exclude`로 바꿨다.

| 피드 | 결과 | 원인 | 조치 |
| --- | --- | --- | --- |
| Samsung Developers | 피드 받지 않음 | `robots.txt`가 `/feed`를 금지한다 | 제외 |
| OpenAI Engineering | 피드 403 | 자동 요청 차단. 9/1과 10/25 재확인 때는 통과한 적도 있어 일정하지 않다 | 제외 |
| Kakao Tech | 전부 `too_short` | 피드는 티저뿐이고, 기사 페이지는 본문을 JavaScript 데이터로만 내려준다(Nuxt) | 제외 |
| Towards Data Science | 전부 `too_short` | 피드는 티저뿐이고, 기사 페이지는 보안 서비스가 403으로 막는다 | 제외 |
| Tech in Asia | 전부 `too_short` | 피드는 티저뿐이고, 기사 페이지에서도 본문이 나오지 않는다(유료 기사로 보임) | 제외 |
| Fast Company | 일부 `too_short` | 소프트 페이월 | 유지. 2026-11-21에 제외(아래) |
| VentureBeat | 피드 429 | 첫 요청부터 매번 429. 호스팅(Vercel)이 자동 요청을 막는다 | 제외 |

## 2026-11-21 Fast Company 제외와 티저 기사 제외

- Fast Company의 기사 페이지는 크롤러 요청에 매번 HTTP 403을 준다. 로컬 IP에서도 같고 Chrome에서는 열리므로, AWS IP 대역이 아니라 자동 요청을 막는 것으로 본다.
- 피드 본문은 부제 한 줄과 기사 첫 문단뿐이었다. 한 기사를 원문과 대조해 보니 첫 문단이 그대로 실려 있었고 본문(약 6,000자)의 6% 정도였다. 피드의 19건이 모두 같은 두 문단 구성이고 170~560자였다.
- 그래서 `feeds.csv`에서 `exclude`로 바꾸고, 피드 본문이 1,500자 미만인 기사는 기사 페이지에서 더 긴 본문을 얻지 못하면 보내지 않게 했다(`teaser_only`). 전에는 이런 티저도 500자 이상이면 `from_feed`로 보냈다.

## 아직 정하지 않은 것

- **SQS 전송(5단계).** 지금은 쓰기만 하므로 `seen.db` 기록 시점도 "파일에 쓴 뒤"이다. 전송을 붙이면 "`SendMessage` 성공 뒤"로 옮긴다.
- **prod의 중복 방지 기록.** `seen.db`(SQLite)는 로컬 실행용이다. 개발과 prod는 컨테이너 이미지 Lambda로 돌고, Lambda는 실행이 끝나면 디스크가 사라지므로 같은 내용을 DynamoDB(`scrolit-dev-crawler-seen`)에 둔다. 피드 목록은 DynamoDB로 옮기지 않고 `feeds.csv`를 이미지에 넣는다([`roadmap.md`](../roadmap.md) 결정 기록 2026-10-29).
- **Medium 링크의 `?source=rss----...` 파라미터.** 공통 규칙의 추적 파라미터 목록(`utm_*`, `fbclid`)에 없어서 URL에 남는다. 같은 글이 다른 경로로 들어오면 `article_id`가 달라질 수 있다. → 그대로 두기로 했다. 값이 피드마다 고정이고 각 출판물의 피드가 하나뿐이라 같은 글은 같은 `article_id`가 된다([`roadmap.md`](../roadmap.md) 결정 기록 2026-10-29).
