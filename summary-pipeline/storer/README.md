# 요약 결과 저장 Lambda (`storer/`)

요약기가 `scrolit-dev-news-summarized` 큐에 보낸 결과 메시지를 백엔드에 넘겨 DB에 저장하게 한다.
SQS 이벤트 소스 매핑이 메시지를 묶어 함수를 부르면, 함수는 메시지마다 백엔드 내부 API를 한 번씩 호출한다.

```
news-summarized 큐 → 이벤트 소스 매핑 → scrolit-dev-news-store
  → POST https://dev.scroll-it.site/internal/news (CloudFront 경유, 공유 토큰)
  → Spring Boot → PostgreSQL (news_card, news_source_link)
  → (2xx 응답의 id를 받아) S3 scrolit-dev-summary-archive-<account-id>/summarized/v3/dt=YYYY-MM-DD/<article_id>.json
```

API 형식, 응답 코드, 메시지 → DB 대응은 GitHub 이슈 #21에 있다. 인프라와 켜는 순서는
[`infra/dev/README.md`의 "요약 결과 저장 Lambda"](../../infra/dev/README.md#요약-결과-저장-lambda)에,
S3 분석 아카이브 인프라와 Glue 테이블 정의는 [`infra/dev/summary_archive.tf`](../../infra/dev/summary_archive.tf)에 있다.

## 동작

- 메시지 본문을 **그대로** POST한다. 필드를 고르고 DB에 반영하는 것은 백엔드가 한다.
- 2xx면 API 저장 성공이다. 백엔드는 새 기사에 201, 이미 있는 `article_id`에 200을 주며 두 경우 모두 응답 본문으로 `{"id": <news_card_id>}`를 반환한다.
- `ARCHIVE_BUCKET`이 설정되어 있으면 2xx 응답에서 `id`를 읽은 뒤, Athena 조회용 단일 행 NDJSON(`news_card_id`, `article_id`, 공통 속성, `lines`, 원본 `message` 문자열)을 `summarized/v3/dt=YYYY-MM-DD/<article_id>.json`에 쓴다(`dt`는 `summarization.summarized_at` UTC 날짜 기준). S3 쓰기나 `id` 파싱에 실패하면 해당 메시지를 실패로 보고해 재시도한다(`Reason=other`). `200`(기존 기사 존재) 응답에서는 S3 조건부 쓰기(`IfNoneMatch="*"`)를 사용해, 1차 시도에서 S3 쓰기만 실패한 재시도는 정상 적재하되 이미 아카이브된 같은 날 재요약·중복 전달은 `PreconditionFailed`(412)로 원본 아카이브를 보존한다(#63).
- 그 밖의 응답이나 네트워크 오류는 그 메시지만 실패로 보고한다(Powertools `BatchProcessor`, `ReportBatchItemFailures`).
  SQS가 visibility timeout(300초) 뒤 다시 전달하고, 3번 실패하면 DLQ로 옮긴다.
- 배치 전체가 실패해도 예외를 내지 않고 전부 실패로 보고한다(`raise_on_entire_batch_failure=False`).
- 토큰은 SSM `/scrolit/dev/internal-api-token`에서 실행 환경마다 한 번 읽는다. API가 401을 주면 다음 호출에서 다시 읽는다.
- 실패한 메시지는 WARNING 로그 한 줄을 남긴다. 상태 코드나 네트워크 예외, `article_id`, 받은 횟수가 들어 있고, 이번이 마지막 시도면 DLQ로 간다고 적는다.
  Powertools `BatchProcessor`는 예외를 DEBUG로만 남기므로, 이 로그가 없으면 실패가 로그에 보이지 않는다.
  이 줄들은 `infra/dev/pipeline_dashboard.tf`의 6행 실패 로그 표에 모인다. 줄 형식을 바꾸면 표의 쿼리도 확인한다.

| 환경 변수 | 값 |
| --- | --- |
| `API_URL` | `https://dev.scroll-it.site/internal/news` (`var.internal_api_path`) |
| `TOKEN_PARAMETER` | `/scrolit/dev/internal-api-token` |
| `TOKEN_HEADER` | `X-Internal-Token` (`var.internal_api_token_header`) |
| `REQUEST_TIMEOUT_SECONDS` | `8` |
| `MAX_RECEIVE_COUNT` | `3` (결과 큐 재전달 정책의 `maxReceiveCount`). `DlqBound` 계산에 쓴다 |
| `ARCHIVE_BUCKET` | S3 분석 아카이브 버킷 이름(`scrolit-dev-summary-archive-<account-id>`). 비어 있으면 S3 쓰기를 건너뛴다 |
| `ARCHIVE_PREFIX` | 아카이브 키 접두사(기본값 `summarized/v3`) |

## 메트릭과 로그

호출마다 Powertools `Metrics`로 CloudWatch EMF 로그를 남긴다. 네임스페이스는 `ScrolIT/NewsStore`, 차원은 `FunctionName`이다.
그래프는 `infra/dev/pipeline_dashboard.tf`의 4, 5행에, 실패 로그 표는 6행에, 알람은 `infra/dev/news_store.tf`에 있다. 설계와 결정 기록은 GitHub 이슈 #27이다.

| 메트릭 | 단위 | 값 |
| --- | --- | --- |
| `Stored` | Count | 201 응답 수. 200(이미 저장된 기사)은 성공이지만 세지 않는다 |
| `StoreFailed` | Count | 실패한 메시지 수. 차원 `Reason`이 없는 쪽이 합계이고 알람이 이 값을 본다 |
| `StoreFailed` (차원 `Reason`) | Count | 실패 한 건마다 1. `Reason`은 `4xx`, `5xx`, `network`, `other` |
| `DlqBound` | Count | 실패했고 받은 횟수가 `MAX_RECEIVE_COUNT` 이상인 메시지 수. 이번 실패로 DLQ에 간다 |
| `ApiLatency` | Milliseconds | HTTP 응답을 받은 `post()` 한 번의 시간. 네트워크 오류는 넣지 않는다 |
| `EndToEndLatency` | Seconds | 201일 때, 지금 시각에서 `article.crawled_at`을 뺀 값 |
| `SummaryToStoreLatency` | Seconds | 201일 때, 지금 시각에서 `summarization.summarized_at`을 뺀 값 |

- `Stored`, `StoreFailed`(합계), `DlqBound`는 0이어도 호출마다 보낸다. 0은 "실패 없이 돌았다", 값이 없으면 "돌지 않았다"(매핑이 꺼져 있음)로 읽는다.
- `Reason`별 `StoreFailed`는 실패가 있을 때만 나온다. `other`는 4xx와 5xx 밖의 상태 코드, 그리고 요청을 보내기 전의 오류(SSM에서 토큰을 읽지 못한 경우 등)다.
  이슈 #27에는 `4xx`, `5xx`, `network` 셋만 있었으나, 합계가 실제 실패 수와 맞도록 `other`를 더했다.
- 실패 한 건마다 나가는 EMF 줄에는 `article_id`, `status`(네트워크 오류면 `null`), `receive_count`, `message_id`가 속성으로 들어간다.
  차원이 아니라서 메트릭 수는 늘지 않고, Logs Insights로 실패한 기사를 찾을 수 있다.

```
filter ispresent(Reason)
| fields @timestamp, Reason, status, article_id, receive_count
| sort @timestamp desc
```

- 메트릭 이름은 `handler.py` 위쪽 상수에 모았다. EMF는 이름을 검사하지 않으므로, 이름을 바꾸면 `infra/dev`의 알람과 대시보드도 함께 바꿔야 한다.

## 의존성

함수에 넣는 파일은 `storer/handler.py` 하나다. Powertools는 AWS가 공개한 Lambda 레이어
(`AWSLambdaPowertoolsPythonV3-python313-x86_64`)로, boto3는 Lambda 런타임으로 받는다.
`infra/dev`의 `archive_file`은 함수 생성에 쓰는 초기 ZIP을 만든다. 이후 `main`의 코드 변경은
[저장 Lambda 배포 워크플로](../../.github/workflows/deploy-news-store.yml)가 테스트를 통과하면 ZIP으로 올린다.
`handler.py`에 다른 패키지를 import하면 Lambda에서 실패하므로 표준 라이브러리만 쓴다.

## 테스트

로컬에 띄운 HTTP 서버를 백엔드 대신 써서, 요청 본문·헤더와 응답 코드별 처리를 확인한다. AWS가 필요 없다.
테스트에는 Python 3.13과 uv를 사용한다. `pytest`와 테스트용 Powertools는 `pyproject.toml`의 `dev` 그룹에 선언하며, `uv.lock`에 고정한 버전으로 설치한다.

```bash
cd summary-pipeline/storer
uv run --locked --python 3.13 python -m pytest -q
```
