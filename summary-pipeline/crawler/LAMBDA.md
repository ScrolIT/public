# 크롤러 Lambda

크롤러를 컨테이너 이미지 Lambda로 돌리는 부분이다. 개발과 prod 모두 이 방식이다([`../roadmap.md`](../roadmap.md)의 "크롤러 실행: 컨테이너 이미지 Lambda"). 피드를 읽고 메시지를 만드는 부분은 [`RUN_GUIDE.md`](RUN_GUIDE.md)의 크롤러 코드를 **고치지 않고 그대로** 쓴다. 여기서 더하는 것은 결과를 SQS로 보내는 부분, 중복 방지 기록을 DynamoDB에 두는 부분, 보내지 못한 메시지를 보류했다가 다시 보내는 부분이다.

## 파일

| 파일 | 내용 |
| --- | --- |
| `scrolit_crawler/lambda_handler.py` | 진입점 `handler()`. 보류 메시지를 먼저 보내고(`resend_pending()`), 피드마다 `cli.crawl_feed()`를 불러 만든 메시지를 보내거나 보류한다(`run()`). 보류가 남으면 에러로 끝낸다(`finish()`) |
| `scrolit_crawler/aws.py` | `SqsSender`(메인 큐 / DLQ 분기), `DynamoSeenStore`(`seen.py`의 `SeenStore`와 같은 인터페이스), `PendingStore`(보내지 못한 메시지 보관) |
| `requirements-lambda.txt` | `requirements.txt`에 `boto3`를 더한 것 |
| `Dockerfile`, `Dockerfile.dockerignore` | 람다 Python 3.13 베이스 이미지. 빌드 컨텍스트는 레포 루트 |
| `tests/test_lambda.py` | 가짜 SQS·DynamoDB 클라이언트로 전송, 기록, 보류와 재전송, 실패 후 SQS 호출 중단, DLQ 분기, 에러 종료 확인 |

## 동작

1. **보류 메시지부터 보낸다.** 이전 실행이 보내지 못한 메시지를 보류 테이블에서 오래된 것부터 꺼내 보내고, 보낸 것은 지운다.
2. `feeds.csv`에서 `include`인 피드를 읽는다.
3. 피드마다 `crawl_feed()`를 부른다. 본문 선택, 정제, `article_id`, 8만 자 자르기, 스키마 검증은 로컬 CLI와 같다. 이미 기록된 `article_id`는 DynamoDB를 보고 본문을 받기 전에 건너뛴다.
4. 메시지를 보낸다. `content.truncated`가 `true`면 DLQ, 아니면 메인 큐다([`common/README.md`](../common/README.md)). 성공하면 기록 테이블에 적는다.
5. **전송이 실패하면 보류한다.** 메시지 전체를 보류 테이블에 넣고, 같은 트랜잭션으로 기록 테이블에도 적는다. 기록해 두므로 다음 실행의 `crawl_feed()`는 이 기사를 건너뛰고, 1단계만 다시 보낸다.
6. 집계를 로그(`feeds=60 {...}`)와 반환값으로 남긴다. 보류가 하나라도 남았으면 `MessagesHeld` 예외로 끝낸다. 실패한 실행은 람다의 Errors 지표에 잡히고, 알람(`infra/dev/crawler.tf`의 `crawler_errors`)이 울린다.

**보류가 필요한 이유.** `crawl_feed()`는 피드마다 최신 `MAX_PER_FEED`건만 본다. 전송이 실패한 기사를 기록만 하지 않고 두면, 다음 실행 전에 새 글이 그만큼 올라왔을 때 범위 밖으로 밀려나 다시 보낼 길이 없다(PR #16 리뷰). 바쁜 피드는 1시간에 약 8건이 올라온다(2026-10-29 측정).

**한 번 실패하면 그 실행에서는 SQS를 더 부르지 않는다.** boto3는 실패한 요청을 백오프를 두며 최대 5번까지 시도하므로(기본 `legacy` 재시도), 여기까지 실패가 올라왔다면 순간 오류가 아닐 가능성이 높다. 메시지마다 그 재시도를 기다리면 실행이 타임아웃을 넘길 수 있어서, 남은 메시지는 바로 보류한다. 1단계에서 실패해도 마찬가지다. 피드 수집은 계속한다. 장애 중에도 새 글의 본문을 보류 테이블에 받아 두어야, 범위 밖으로 밀려나기 전에 지킬 수 있다.

**보류 메시지는 버리지 않는다.** 보낼 수 있을 때까지 매 실행이 다시 시도하고, 그동안 알람이 남아 있다. 원인(큐 URL, 권한 등)을 고치면 다음 실행에서 한꺼번에 나간다. 재전송 후 삭제가 실패하면 다음 실행에서 한 번 더 보내게 되는데, 저장 쪽이 `article_id` UNIQUE로 중복을 버린다.

DynamoDB 조회나 기록, 보류가 실패하면 예외가 그대로 올라가 그 실행은 실패하고 알람이 온다. 이미 보낸 메시지는 큐에 남는다. 처리하지 못한 기사는 다음 실행에서 다시 수집하지만, 그 전에 새 글에 밀려 범위를 벗어난 기사는 잃을 수 있다.

집계 키 전체(수집 단계와 전송 단계)와 키 사이의 관계는 [`RUN_GUIDE.md`의 "집계 키"](RUN_GUIDE.md#집계-키)에 모아 두었다. 전송 단계 키(`sent_*`, `send_error`, `held`, `resent_*`, `resend_error`, `still_held`)는 Lambda에만 있다.

보낸 기사는 하나씩 INFO 로그로 남는다. 이번에 수집한 기사는 `[사이트] sent to main: <URL>`, 보류했다가 다시 보낸 기사는 `resent to main: <URL>` 형식이다(DLQ로 간 기사는 `main` 대신 `dlq`). 대부분 `skipped_seen`인 실행에서 실제로 보낸 기사를 찾을 때 쓴다.

```
fields @timestamp, @message
| filter @message like / sent to (main|dlq): / or @message like /resent to (main|dlq): /
| sort @timestamp desc
```

### 기존 코드를 고치지 않은 방법

- `crawl_feed()`는 `seen`의 `lookup()`, `contains()`, `add()`, `record_failure()`를 쓰므로, 같은 인터페이스를 가진 `DynamoSeenStore`를 그대로 넘긴다. 보류도 `crawl_feed()` 밖에서 한다. 보류한 기사를 기록 테이블에 함께 적어 `crawl_feed()`가 건너뛰게 하므로, 피드 처리 코드는 보류를 모른다.
- `seen` 테이블에는 발송 완료(`status` 속성 없음), 실패 누적(`status="failed"`), 포기(`status="abandoned"`)가 함께 들어간다. TTL은 두지 않는다. 크롤러 규칙을 고친 뒤 포기한 기사를 다시 시도하려면 해당 기사의 `article_id`(정규화 URL의 SHA-256) 항목을 `scrolit-dev-crawler-seen`에서 삭제한다.

```bash
# 특정 URL의 포기 기록 삭제 예시
AID=$(python3 -c 'import sys; from scrolit_crawler.message import article_id, normalize_url; print(article_id(normalize_url(sys.argv[1])))' "https://example.com/post")
aws dynamodb delete-item --region ap-northeast-2 \
  --table-name scrolit-dev-crawler-seen \
  --key "{\"article_id\":{\"S\":\"$AID\"}}"
```
- `feeds.py`와 `message.py`는 레포 안의 상대 경로로 `feeds.csv`와 스키마를 찾는다. 이미지 안에서도 `LAMBDA_TASK_ROOT` 아래에 레포와 같은 구조(`rss-list/`, `summary-pipeline/common/`, `summary-pipeline/crawler/scrolit_crawler/`)로 파일을 두어 경로를 그대로 쓴다.
- 실행 루프(`lambda_handler.run()`)는 CLI의 `main()`과 10줄 정도 겹친다. `main()`을 나누는 대신 겹치는 쪽을 택했다.

## 환경 변수

| 변수 | 기본값 | 내용 |
| --- | --- | --- |
| `NEWS_QUEUE_URL` | (필수) | `scrolit-dev-news-crawled` 큐 URL |
| `NEWS_DLQ_URL` | (필수) | `scrolit-dev-news-crawled-dlq` 큐 URL |
| `SEEN_TABLE_NAME` | (필수) | 중복 방지 기록 테이블. 파티션 키 `article_id`(문자열) |
| `PENDING_TABLE_NAME` | (필수) | 보류 테이블. 파티션 키 `article_id`(문자열) |
| `MAX_PER_FEED` | `3` | 피드마다 확인할 최신 항목 수 |
| `MAX_FAIL_ATTEMPTS` | `3` | 기사당 최대 실패 시도 횟수(`teaser_only`·`too_short`). 이 횟수에 도달하면 포기 상태로 기록해 이후 건너뛴다(`0`이면 비활성화) |
| `WORKERS` | `8` | 동시에 처리하는 피드 수 |

리전과 자격증명은 Lambda가 넣어 주는 값(실행 역할)을 쓴다.

## 빌드

레포 루트에서 빌드한다. Lambda는 x86_64로 만든다. EC2의 ARM 아키텍처와 독립적이며, 로컬 x86 환경에서 에뮬레이션 없이 빌드할 수 있다.

```bash
docker build --platform linux/amd64 --provenance=false -f summary-pipeline/crawler/Dockerfile -t scrolit-crawler .
```

`Dockerfile.dockerignore`가 이미지에 넣을 파일만 빌드 컨텍스트로 보낸다. 2026-10-29 빌드에서 이미지는 약 940MB였다(컨테이너 이미지 Lambda 상한 10GB).

## 로컬에서 실행

람다 베이스 이미지에는 런타임 에뮬레이터가 들어 있어서, 컨테이너를 띄우면 8080 포트로 함수를 호출할 수 있다. 로컬 아키텍처(대개 amd64)로 빌드한다.

실제 AWS 대신 [moto](https://docs.getmoto.org/) 서버로 SQS와 DynamoDB를 흉내 낼 수 있다. boto3는 `AWS_ENDPOINT_URL`이 있으면 그 주소로 보낸다.

```bash
pip install 'moto[server]' boto3
moto_server -H 127.0.0.1 -p 5055 &
```

큐 두 개와 테이블 두 개를 만든다(boto3 기준, 리전은 `AWS_DEFAULT_REGION`으로 준다).

```python
import boto3
sqs, ddb = boto3.client("sqs"), boto3.client("dynamodb")
for q in ["scrolit-dev-news-crawled", "scrolit-dev-news-crawled-dlq"]:
    sqs.create_queue(QueueName=q)
for t in ["scrolit-dev-crawler-seen", "scrolit-dev-crawler-pending"]:
    ddb.create_table(TableName=t, BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[{"AttributeName": "article_id", "AttributeType": "S"}],
        KeySchema=[{"AttributeName": "article_id", "KeyType": "HASH"}])
```

Lambda처럼 읽기 전용 파일시스템으로 띄우고 호출한다.

```bash
docker build -f summary-pipeline/crawler/Dockerfile -t scrolit-crawler .
docker run --rm -d --name crawler-lambda --network host --read-only --tmpfs /tmp \
  -e AWS_ACCESS_KEY_ID=x -e AWS_SECRET_ACCESS_KEY=x -e AWS_DEFAULT_REGION=ap-northeast-2 \
  -e AWS_ENDPOINT_URL=http://127.0.0.1:5055 \
  -e NEWS_QUEUE_URL=http://127.0.0.1:5055/123456789012/scrolit-dev-news-crawled \
  -e NEWS_DLQ_URL=http://127.0.0.1:5055/123456789012/scrolit-dev-news-crawled-dlq \
  -e SEEN_TABLE_NAME=scrolit-dev-crawler-seen -e PENDING_TABLE_NAME=scrolit-dev-crawler-pending \
  -e MAX_PER_FEED=2 \
  scrolit-crawler
curl -s -X POST http://127.0.0.1:8080/2015-03-31/functions/function/invocations -d '{}'
```

## 2026-10-29 로컬 실행 결과

위 방법(moto, 읽기 전용 파일시스템)으로 실제 피드에 대해 두 번 호출했다.

| | 결과 | 시간 |
| --- | --- | --- |
| 첫 호출 | `sent_main` 113, `from_feed` 71, `from_page` 42, `too_short` 4, `feed_error` 1 | 20초 |
| 두 번째 호출 | `skipped_seen` 113, `sent_main` 1(그 사이 새로 올라온 글), `too_short` 3, `feed_error` 1 | 13초 |

- 메인 큐의 메시지 114건은 모두 스키마를 통과했고, DynamoDB 기록 114건과 `article_id`가 일치했다. DLQ는 0건이었다.
- `feed_error`는 The Verge 피드의 403이다. 10/25 실행 때는 없었다. 이 실행 환경의 IP가 막혔는지 확인하지 못했다.
- 두 번째 호출도 13초가 걸린 것은, 모든 피드를 다시 받고 `too_short` 기사의 페이지를 매번 다시 받기 때문이다(`RUN_GUIDE.md`의 "본문을 못 얻은 기사의 재시도").
- 실제 AWS의 실행 역할, Lambda의 메모리별 실행 시간, AWS IP 대역에서의 차단 여부는 아직 확인하지 않았다.

### 보내지 못했을 때 (2026-10-29)

같은 방법으로, 메인 큐 URL을 없는 큐로 바꿔 SQS에 보낼 수 없는 상황을 만들고 세 번 호출했다.

| | 상황 | 결과 | 시간 |
| --- | --- | --- | --- |
| 1회 | 큐 URL 잘못됨 | `send_error` 1, `held` 113. SQS 호출은 첫 1번뿐. `MessagesHeld`로 실패 종료 | 29초 |
| 2회 | 큐 URL 고침 | `resent_main` 113, `skipped_seen` 113. 정상 종료 | 14초 |
| 3회 | 평소 | `sent_main` 1(새 글), `skipped_seen` 113 | 12초 |

메인 큐에는 114건이 중복 없이 들어갔고, 모두 스키마를 통과했다. 보류 테이블은 비었다.

## AWS 배포 확인 (2026-10-29)

ECR, Lambda, DynamoDB 테이블, 실행 역할, 스케줄과 알람을 Terraform으로 생성했다. 최초 arm64 호출에서 563건, 다음 호출에서 7건을 보냈다. 이후 Lambda와 이미지를 x86_64로 함께 전환했다. EC2는 기존 ARM 설정을 유지한다.

전환 후 실제 호출 결과:

| 호출 | 시간(클라이언트 기준) | 결과 |
| --- | --- | --- |
| 첫 호출 | 23.8초 | `skipped_seen` 562, `too_short` 16, 전송 없음 |
| 두 번째 호출 | 21.2초 | `skipped_seen` 562, `sent_main` 1, `too_short` 15 |

두 호출 모두 함수 오류 없이 끝났다. 기록 테이블은 571건, 보류 테이블과 DLQ는 0건이었다. 기존 기록을 그대로 재사용했고, `deployed` 태그는 새 x86_64 이미지에 옮겼다. Terraform 계획에 추가 리소스 변경이 없음을 확인하고 상태를 반영했다. 스케줄은 `DISABLED`로 유지한다. 피드 내용과 신규 기사 수가 달라 이 수치로 ARM과 x86의 성능을 비교하지 않는다.

## 수집량 메트릭 (배포 대기)

Lambda 실행이 끝나면 `finish()`가 일반 집계 로그와 함께 EMF JSON을 한 번 출력한다. CloudWatch Logs가 `ScrolIT/Crawler` 네임스페이스의 커스텀 메트릭으로 추출한다. 추가 라이브러리나 `cloudwatch:PutMetricData` 권한은 필요 없다. 차원은 `FunctionName` 하나이며 URL·기사 ID·요청 ID는 넣지 않는다.

| 메트릭 | 계산 | 의미 |
| --- | --- | --- |
| `ArticlesCollected` | `from_feed + from_page` | 본문 확보와 스키마 검증을 통과해 새 메시지로 만든 기사 수. DLQ 대상과 전송 보류 대상도 포함 |
| `ArticlesSent` | `sent_main` | 이번에 수집한 기사 중 메인 큐 전송 성공 건수. 이전 보류분 재전송과 DLQ 전송은 제외 |
| `ArticlesSkippedSeen` | `skipped_seen` | 기존 기록으로 건너뛴 기사 수 |
| `ArticlesHeld` | `held` | 이번 실행에서 새로 보류한 기사 수. 이전부터 남아 있던 보류 건수와는 다름 |
| `FetchBlocked` | `feed_blocked + page_blocked` | 피드나 기사 페이지 요청이 HTTP 401·403·429·451로 거부된 건수(`Hacker News: Show HN`의 외부 기사 페이지 차단은 제외) |
| `FeedErrors` | `feed_error` | 이번 실행에서 쓰지 못한 피드 수. 받지 못했거나(HTTP 오류, 타임아웃, robots.txt 금지 등) 항목이 없는 피드. 피드가 401·403·429·451이면 `FetchBlocked`에도 잡힌다 |
| `FeedsStale` | `stale_feed` | 최신 글이 `stale_after_days`(기본 180일)보다 오래된 피드 수. 피드는 정상으로 받아지므로 다른 메트릭이나 오류로는 보이지 않는다 |

0건인 메트릭도 0으로 출력한다. 보류 때문에 `MessagesHeld`로 실패하는 실행도 예외 발생 전에 메트릭을 남긴다. 다만 DynamoDB 오류나 타임아웃 등으로 `finish()`에 도달하지 못하면 메트릭이 없으므로, 수집량 0과 실행 실패를 구분할 때 기존 `AWS/Lambda`의 `Errors`·`Invocations`를 함께 본다. 로컬 실행에서는 `AWS_LAMBDA_FUNCTION_NAME`이 없으면 EMF를 출력하지 않는다.

`infra/dev/crawler_dashboard.tf`는 `scrolit-dev-crawler` 대시보드를 정의한다. 최근 7일에 대해 `Articles*` 네 메트릭의 시간별 합계(`Sum`, 3600초), 수집 기사 수의 일별 합계(`Sum`, 86400초, UTC 기준), `FetchBlocked`와 `FeedErrors`의 시간별 합계를 그래프 7개(한 줄에 세 개)로 표시하고, 그 아래에 Logs Insights 표 두 개를 둔다. 실행마다 남는 집계 로그(`feeds=60 {...}`)만 고른 표(최근 200줄)와, 집계 줄·보낸 기사 링크·WARNING·ERROR·타임아웃을 레벨 열과 함께 모은 표(최근 500줄)다. 보낸 기사 링크는 정상 동작이므로 INFO로 남기고, 표에는 레벨이 아니라 내용으로 골라 넣는다. 이 수치는 수집 처리 건수이며 최종 DB의 고유 기사 수가 아니다. EMF 로그 추출 자체의 중복 전달도 가능하므로 정확한 결산 값으로 쓰지 않는다.

현재는 코드와 Terraform 설정만 작성했다. 사용자가 크롤러 이미지를 다시 빌드·배포하고 대시보드 Terraform을 적용해야 그래프가 나타난다. 이미지 배포는 `infra/dev/README.md`의 순서를 따른다. 과거 로그는 새 메트릭으로 소급 집계되지 않는다. 새 배포 후 호출한 다음 CloudWatch의 Metrics → `ScrolIT/Crawler` → `FunctionName`에서 값을 확인한다.

EMF 방식과 권한은 [AWS 공식 문서](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch_Embedded_Metric_Format.html)를 따른다. 커스텀 메트릭 7개와 로그·대시보드·알람에는 해당 CloudWatch 요금이 적용된다. 피드 상태 알람 세 개는 `infra/dev/README.md`의 "피드 상태 알람"에 있다.

### 차단 건수 (`FetchBlocked`)

AWS IP 대역에서 나가는 요청을 일부 사이트가 막는지 보려고 더했다. 다만 **응답 코드만으로는 IP 차단과 User-Agent 기반 봇 차단을 구분할 수 없다.** 이 메트릭은 "AWS에서 거부당한 요청 수"까지만 알려 준다. 어느 사이트인지는 메트릭 차원으로 나누지 않았다. 피드 60개가 각각 커스텀 메트릭이 되어 비용이 크게 늘기 때문이다. 대신 로그에서 찾는다.

```
fields @timestamp, @message
| filter @message like /feed fetch failed: HTTP (401|403|429|451)/ or @message like /page blocked/
| sort @timestamp desc
```

걸린 사이트를 로컬(AWS 밖)에서 같은 User-Agent로 받아 보고, 로컬에서는 성공하면 IP 차단으로 본다. 503은 넣지 않았다. 일시적인 서버 오류와 구분할 수 없기 때문이다. robots.txt 금지와 응답이 없는 오류(타임아웃, 연결 실패)도 세지 않는다.

## 자동 배포 (AWS 권한 적용 및 워크플로 실행 대기)

`.github/workflows/deploy-crawler.yml`과 `scripts/deploy-crawler.sh`를 작성했다. `main`의 크롤러 관련 변경을 테스트한 뒤 amd64 이미지를 ECR에 push하고 빌드 digest로 Lambda를 갱신한다. 갱신 성공과 실제 이미지 일치를 확인한 뒤 `deployed` 태그를 이동한다. 실패하면 워크플로가 실패하고, 갱신이 확인되지 않은 이미지로 `deployed`를 옮기지 않는다.

최초 실행 전 `infra/bootstrap/app_deploy_role.tf`의 크롤러 ECR push 및 Lambda 코드 갱신·조회 권한을 적용해야 한다. 기존 GitHub 시크릿 `AWS_ROLE_ARN`을 사용한다. 테스트·트리거·수동 실행과 실패 처리는 [scripts/README.md](../../scripts/README.md#크롤러-lambda-자동-배포)를 참고한다. 현재는 파일과 정책만 작성했으며 실제 GitHub Actions 배포는 확인하지 않았다. Terraform 적용이나 함수 수동 호출은 워크플로에서 하지 않는다.
