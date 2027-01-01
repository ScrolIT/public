# 크롤러

모듈 구조, 인터페이스와 의존 관계, 크롤링 방식, 사이트별 전용 규칙, 실패 처리는 공식 문서 [`docs/summary-pipeline/crawler/README.md`](../../docs/summary-pipeline/crawler/README.md)에 정리되어 있다. 진행 이력은 [`../roadmap.md`](../roadmap.md) 3절에 있다.

- **크롤러 `scrolit_crawler/`**: [`rss-list/feeds.csv`](../../rss-list/feeds.csv)의 피드를 읽어 기사마다 v1 메시지를 만든다. 로컬 CLI 사용법과 집계 키는 [`RUN_GUIDE.md`](RUN_GUIDE.md)에 있다.
- **Lambda `scrolit_crawler/lambda_handler.py`**: 위 크롤러를 그대로 써서 메시지를 SQS로 보내고, 처리 이력을 DynamoDB에 기록한다. 개발과 prod 모두 이 방식으로 돌린다. 빌드와 로컬 실행은 [`LAMBDA.md`](LAMBDA.md)에 있다.
- **테스트용 스텁 `send-test-message.sh`**: 요약기(poller)와 모델 서버의 동작을 확인할 수 있게 텍스트 파일 하나를 큐에 넣는다. 아래에서 설명한다.

## `send-test-message.sh`

텍스트 파일 하나를 [v1 메시지](../common/README.md)로 감싸 `scrolit-dev-news-crawled` 큐에 보낸다. 파일의 첫 줄이 제목, 나머지가 본문이다. 두 번째 인자로 제목을 주면 파일 전체가 본문이 된다.

```bash
./send-test-message.sh samples/short-en.txt
./send-test-message.sh samples/short-ko.txt "원하는 제목"
./send-test-message.sh -n samples/short-en.txt   # 보내지 않고 메시지만 출력
```

- 실행할 때마다 `https://test.scroll-it.site/stub/<시각>-<난수>` 형식의 새 URL을 만든다. 그래서 `article_id`가 매번 달라지고, 같은 파일을 다시 보내도 결과를 저장할 때 중복으로 버려지지 않는다.
- `source.site_name`은 `Test Stub`으로 고정되어 있어서 저장된 결과에서 테스트 데이터를 골라낼 수 있다.
- 본문이 8만 자를 넘으면 실제 크롤러 규칙대로 잘라서 `scrolit-dev-news-crawled-dlq`로 보낸다. 이때 DLQ 알람이 울린다.
- 필요한 도구는 `aws`(CLI v2), `jq`, `sha256sum`이다. `-n`에는 `aws`가 필요 없다.
- 큐 이름은 `NEWS_QUEUE_NAME`, `NEWS_DLQ_NAME`으로, 리전은 `AWS_REGION`(기본 `ap-northeast-2`)으로 바꿀 수 있다.

### 자격증명

AWS CLI의 기본 자격증명 순서를 따른다(`AWS_PROFILE`, 환경 변수). 로컬에서 관리자 프로필로 실행한다.

```bash
AWS_PROFILE=<관리자 프로필> ./send-test-message.sh samples/short-en.txt
```

개발용 EC2의 인스턴스 역할에는 큐에 보낼 권한이 없다(크롤러를 Lambda로 옮기면서 지웠다).

operator 사용자(`scrolit-dev-operator`)와 poller 사용자(`scrolit-dev-poller`)는 큐에 보낼 수 없다.

### 긴 글 테스트

8만 자를 넘는 샘플은 저장소에 두지 않는다. 필요하면 만들어 쓴다.

```bash
python3 -c "print('긴 테스트 문장입니다. ' * 7000)" > /tmp/long.txt
./send-test-message.sh /tmp/long.txt "긴 글 테스트"
```

테스트가 끝나면 DLQ에서 보낸 메시지만 지운다. 큐가 비면 알람이 `OK`로 돌아온다. 실제로 실패한 기사가 함께 있을 수 있으므로 `purge-queue`로 큐 전체를 비우지 않는다.

```bash
url=$(aws sqs get-queue-url --queue-name scrolit-dev-news-crawled-dlq --query QueueUrl --output text)
# 스크립트가 출력한 article_id와 같은 메시지를 찾아 ReceiptHandle을 확인한다. 안 보이면 다시 실행한다
aws sqs receive-message --queue-url "$url" --max-number-of-messages 10 --visibility-timeout 60 --output json |
  jq '.Messages[] | {ReceiptHandle, article_id: (.Body | fromjson? | .article_id)}'
aws sqs delete-message --queue-url "$url" --receipt-handle "<ReceiptHandle>"
```

## `samples/`

내용을 지어낸 짧은 기사다. 실제 발표가 아니다. 첫 줄이 제목이다.

| 파일 | 내용 |
| --- | --- |
| `short-en.txt` | 영문, 메시지 큐 최대 크기 확대 |
| `short-ko.txt` | 한국어, 데이터베이스 벡터 검색 기본 제공 |
