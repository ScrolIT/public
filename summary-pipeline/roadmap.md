# summary-pipeline 로드맵

뉴스 수집부터 요약 저장까지의 파이프라인 진행 상황을 관리한다. 항목을 끝내면 체크하고 날짜를 적는다.
방향이 바뀌면 지우지 말고 취소선과 사유를 남긴다.

## 구성

설계를 바꾼 이유는 [결정 기록](#결정-기록)에 날짜별로 남긴다.

```
크롤러 ──▶ SQS news-crawled ──▶ 요약기(poller) ◀──▶ 모델 서버(llama.cpp)
   │            │ 3번 실패           ▼
   │            │            SQS news-summarized ──▶ 저장 Lambda ──▶ DB
   │            │                    │ 3번 실패       ON CONFLICT DO NOTHING
   │            │                    ▼
   │            │            SQS news-summarized-dlq ──▶ CloudWatch 알람 ──▶ SNS ──▶ incident.io ──▶ Slack
   │            ▼
   └ 8만 자 초과 ▶ SQS news-crawled-dlq ──▶ CloudWatch 알람 ──▶ SNS ──▶ incident.io ──▶ Slack
```

- 알람은 2026-12-26부터 이메일 대신 incident.io로 간다([전환 기록](../infra/dev/README.md#전환-기록-2026-12-26)).
- 모델 서버가 죽어 있으면 요약기는 메시지를 받지 않는다. 메시지는 메인 큐에 남는다. 클라우드 LLM으로 넘기는 대체 경로는 7절(추후).
- 중복은 저장하는 쪽이 `article_id` UNIQUE로 막는다. 요약기는 DB를 볼 수 없으므로 요약 전에 검사하지 않는다.

| 디렉터리 | 내용 | 상태 |
| --- | --- | --- |
| `common/` | 크롤러와 요약기, 저장 쪽이 함께 쓰는 메시지 스키마 | 크롤링 v1 확정, 요약 결과 v3(카테고리, 근거 문장, 검증 블록). 백엔드는 v3만 받음 |
| `crawler/` | 피드를 읽고 본문을 정제해 큐에 보내는 크롤러 | 피드 수집과 메시지 생성까지 로컬 실행 가능, SQS 전송 전. 테스트용 스텁 포함 |
| `poller/` | 큐에서 메시지를 받아 요약하고 결과 큐에 보내는 요약기 | 로컬에서 모델 서버 연동 확인, SQS 연동은 apply 후 |
| `llm/` | 요약 모델 서버(llama.cpp `llama-server`, `gemma-4-26B-A4B-it` QAT Q4_0) 컨테이너. 2026-12-01에 vLLM과 `Qwen/Qwen3.5-2B`에서 바꿨다 | 로컬 실행 가능. 모델 파일은 호스트에서 마운트. `compose.yml`로 요약기와 함께 실행 |

### DLQ 분리 설계

GitHub 이슈 #35의 최종안이다. 결과 DLQ와 알람은 적용했고 경로 시험과 분리 전 메시지 정리는 남았다(아래 1절). 큐 이름에서 `scrolit-dev-`를 생략했다.

| DLQ | 들어오는 경로 | 운영자가 판단할 내용 |
| --- | --- | --- |
| 원문 DLQ `news-crawled-dlq` (기존 큐) | `news-crawled`에서 3번 받고도 지우지 못한 기사(SQS가 옮김), 8만 자를 넘어 잘린 기사(크롤러가 직접 보냄) | 요약부터 다시 할지. 크롤러가 보낸 기사는 `content.truncated`가 `true`이고 `DeadLetterQueueSourceArn`이 없다 |
| 결과 DLQ `news-summarized-dlq` (새 큐) | `news-summarized`에서 3번 받고도 지우지 못한 요약 결과(SQS가 옮김) | 이미 만든 요약이 DB와 S3 중 어디까지 저장됐는지 |

- **함께 쓰던 `news-crawled-dlq`를 원문 DLQ로 남기고 결과만 떼어 냈다.** 처음에는 새 큐를 두 개 만들려 했지만, 그러면 `redrive-dlq.sh`가 되돌린 기사가 다른 큐로 돌아와 자동 멈춤이 동작하지 않고, 크롤러 설정 변경과 기존 큐 제거 작업도 필요했다.
- **감수하는 점:** 분리 전 메시지를 정리할 때까지 원문 DLQ 알람은 `ALARM`에 머물러 새 실패를 알리지 못하고, 요약 결과가 섞여 있을 수 있다. 그동안 대시보드로 확인한다.
- **설정:** 보존 기간 14일, `maxReceiveCount` 3은 그대로다. 각 DLQ의 redrive allow policy는 자기 원본 큐만 허용한다.
- **알람:** DLQ마다 대기 메시지의 5분 최댓값이 1 이상이면 확인 필요로 알린다. 수신처는 #81에서 다른 알람과 함께 incident.io로 바꾼다.
- **메시지는 DLQ에 남긴다.** 큐가 곧 남은 할 일 목록이다. 중간에 검토한 DLQ 자동 소비와 S3·Athena 보관(#40), 기사별 Slack 알림(#41), 실패 이력용 DynamoDB는 채택하지 않았다. 도착한 메시지를 바로 치우면 DLQ가 늘 비어 보여 실패를 감지하기 더 어려워진다.
- **보류:** 이미 `ALARM`인 상태의 급증을 알리는 긴급 알람은 기준을 정하지 않았다. DLQ를 나눈 뒤 각 큐의 평소 값을 보고 정한다.

실패 단계별 조사, 적용 후 시험, 분리 전 메시지 정리 절차는 [infra/dev/README.md](../infra/dev/README.md#dlq에-메시지가-왔을-때)에 있다. 정리가 끝났는지는 재처리 cron을 끝내고 11시간 넘게 기다린 뒤 대기, 처리 중, 지연 메시지가 모두 0인지로 확인한다.

### 사후 분석 범위 밖의 백로그

[후속 이슈 #86](https://github.com/ScrolIT/private/issues/86)에서 `news-crawled-backlog`를 복원할 계획이다. 대량 적재한 기사와 장애 후 다시 요약하기로 선별한 기사를 받는다. poller는 메인 큐에서 받을 기사가 없을 때 백로그를 처리한다. 기존 DLQ를 자동으로 비우는 작업은 포함하지 않는다. 구현할 때 우선순위와 만료 위험을 검토한 결정 기록을 이 문서에 연결한다.

## 실행 환경 단계

| 단계 | 크롤러 | 요약기(poller) | 모델 서버 |
| --- | --- | --- | --- |
| 개발 (지금) | 컨테이너 이미지 Lambda (EventBridge Scheduler로 주기 실행, 아래 "크롤러 실행: 컨테이너 이미지 Lambda") | 로컬 컨테이너 | 로컬 컨테이너 (GPU) |
| prod | 컨테이너 이미지 Lambda (개발과 같은 방식) | 온프레미스 Ubuntu VM(QEMU/KVM) 안 단일 노드 k8s의 파드 | 같은 k8s의 별도 파드 (GPU) |
| 이후 | k8s pod (검토) | 미정 | 미정 |

**요약기와 모델 서버는 단계와 관계없이 따로 띄운다.** 한 파드(또는 한 컨테이너)에 묶지 않는다.

- 모델 서버만 GPU를 잡고, 요약기는 GPU 없이 돈다.
- 모델 서버는 여러 요청을 모아 한꺼번에 처리하므로(llama-server의 `--parallel`, vLLM 때는 `--max_num_seqs 86`) 요약기 여러 개가 모델 서버 하나를 함께 쓰는 편이 GPU를 잘 쓴다. llama-server는 슬롯을 늘리면 요청당 컨텍스트가 줄어든다(`common/README.md`의 "모델 컨텍스트 상한").
- 요약기를 재시작하거나 다시 배포해도 모델을 다시 올리지 않는다.
- 요약기는 모델 서버 주소를 환경 변수 `LLM_BASE_URL`로 받는다(2026-12-01까지 `VLLM_BASE_URL`, 지금도 받는다). 로컬은 `http://localhost:8000`, compose와 k8s는 서비스 이름(`http://llm:8000`)이라 단계가 바뀌어도 코드는 그대로다. 주소에 `/v1`은 붙이지 않는다.

**prod의 VM 안 k8s는 9/16 기준 온프레미스 설계를 따른다** (Ubuntu KVM VM 안 단일 노드 k8s). VM 안에서 모델 서버가 GPU를 쓰려면 아래가 모두 필요하다.

1. 호스트 → VM: PCI passthrough(VFIO). BIOS에서 IOMMU(Intel VT-d / AMD-Vi)를 켠다. 넘긴 GPU는 호스트가 쓸 수 없다.
2. VM 안: NVIDIA 드라이버와 NVIDIA Container Toolkit.
3. k8s 안: NVIDIA device plugin(또는 GPU Operator). 파드는 `nvidia.com/gpu: 1`로 GPU를 요청한다.

QEMU와 KVM은 둘 중 하나를 고르는 것이 아니라 함께 쓴다. KVM은 커널의 가상화 가속 모듈이고 QEMU는 VM 장치를 만드는 프로그램이다. KVM 없이 QEMU만 쓰면 매우 느리고 GPU passthrough도 사실상 안 된다.

**AWS 자격증명은 실행 위치에 따라 주는 방법이 다르다.**

- 크롤러는 계속 AWS 안에서 돈다. 개발과 prod 모두 Lambda 실행 역할에 권한을 붙인다. 액세스 키가 필요 없다. 개발 EC2 인스턴스 역할(`infra/dev/iam_server_role.tf`의 `aws_iam_role.dev_server`)의 `SendMessage` 권한은 크롤러용으로 만들었으나, 크롤러가 Lambda로 가면서 쓰는 곳이 없다. 테스트용 스텁(`send-test-message.sh`)은 로컬에서 관리자 프로필로 보낸다.
- 요약기는 개발과 prod 모두 AWS 밖에서 돈다. 인스턴스 역할을 쓸 수 없으므로 큐 권한만 가진 IAM 사용자와 액세스 키를 쓴다. `scrolit-dev-operator`(`infra/dev/iam_operator_user.tf`)와 같은 방식이다. prod에서는 장기 키 대신 IAM Roles Anywhere 또는 OIDC 연동을 검토한다(아래 "poller prod 자격증명 후보").

| 주체 | 큐 | 권한 |
| --- | --- | --- |
| 크롤러 | `news-crawled`, `news-crawled-dlq` | `sqs:SendMessage` (길이 초과 기사를 원문 DLQ로 직접 보내므로 DLQ도 필요) |
| 요약기 | `news-crawled` | `sqs:ReceiveMessage`, `sqs:DeleteMessage`, `sqs:ChangeMessageVisibility`, `sqs:GetQueueAttributes` |
| 요약기 | `news-summarized` | `sqs:SendMessage` |

## 진행 상황

### 1. 메시지 스키마와 큐

- [x] 메시지 스키마 v1 확정 (`common/news-crawled-message.schema.json`, 2026-10-24)
- [x] 후보 피드 기사 길이 측정: 415건 중 8만 자 초과 3건, 모두 탈락한 피드 (2026-10-24)
- [x] SQS 큐와 DLQ, DLQ 알람 Terraform 작성 (`infra/dev/sqs.tf`, 2026-10-24)
- [x] `terraform apply` (2026-10-24)
- [x] SNS 구독 확인 메일의 링크 클릭 (2026-10-25)
- [x] 알람 동작 확인: DLQ에 테스트 메시지를 넣어 ALARM 메일 확인, 삭제 후 OK 메일 확인 (2026-10-25)
- [x] DLQ 메시지 수와 가장 오래된 메시지 나이 그래프: 파이프라인 대시보드 `scrolit-dev-pipeline`을 이 두 그래프로 시작했다. SQS가 옮긴 메시지는 DLQ의 `NumberOfMessagesSent`에 잡히지 않아 유입량 그래프는 넣지 않았다 (`infra/dev/pipeline_dashboard.tf`, 2026-11-11 apply 확인, 2026-11-01)
- [x] 메인 큐·결과 큐 가장 오래된 메시지 나이 그래프: 같은 대시보드에 두 큐를 한 그래프(시간 단위)로 그리고, 두 나이 알람의 기준선을 알람의 `threshold`에서 가져와 가로선으로 표시 (`infra/dev/pipeline_dashboard.tf`, 2026-11-11 apply 확인, 2026-11-01)
- [x] 요약 결과 스키마 v2: `summary.category`(7개 코드)와 `key_points[].evidence`(원문 문장 1~2개)를 더했다. 백엔드는 v1과 v2를 모두 받고, v2는 분류한 카테고리로 저장한다. 근거는 저장하지 않는다 (#52, `common/README.md`의 "요약 결과 메시지 (v2)", 2026-12-01)
- [x] v2 전환: 백엔드 배포를 확인한 뒤 요약기를 갱신하고, 결과 큐와 DLQ에 v1 메시지가 없으면 백엔드의 v1 지원을 지운다 (#52, 2026-12-06 v3 전환과 함께 v1/v2 지원 제거)
- [x] 요약 결과 스키마 v3: 요약 검증과 `verification` 블록. 설계·평가 결과는 [`schema-v3-design.md`](schema-v3-design.md) (#53, 2026-12-06 구현·운영 전환·v2 지원 제거)
- [ ] (추후 결정) 출처별 DLQ 유입 수: 크롤러(길이 초과), 요약기(3번 실패), 저장기(3번 실패)가 각자 세서 메트릭으로 보내기 (2026-11-01 제안)
- [ ] 원본 큐별 DLQ 분리와 대기 알람 (#35, [DLQ 분리 설계](#dlq-분리-설계))
  - [x] Terraform 작성: 결과 DLQ와 알람, 기존 DLQ를 원문 전용으로 제한, 대시보드의 DLQ별 그래프 (2026-12-22)
  - [x] `terraform apply` (AWS에서 결과 DLQ, redrive policy, 알람 확인, 2026-12-23)
  - [ ] 길이 초과, 요약 실패, 저장 실패를 하나씩 시험해 맞는 DLQ로 가는지, 두 알람이 따로 동작하는지 확인
  - [ ] 원문 DLQ에 남은 분리 전 메시지를 정리하고 재처리 cron을 끝낸다

### 2. IAM 권한

- [x] 크롤러: 개발용 EC2 인스턴스 역할에 `SendMessage` 인라인 정책 추가 (2026-10-25)
- [x] poller: 큐 전용 IAM 사용자 `scrolit-dev-poller` 생성 (2026-10-25)
- [x] poller 액세스 키 발급 (`infra/dev/create-operator-access-key.sh poller_user_name scrolit-poller`, 2026-10-25)

### 3. 크롤러 (`crawler/`)

- [x] 테스트용 스텁 `send-test-message.sh`: 텍스트 파일을 v1 메시지로 감싸 큐에 보낸다. 요약기와 vLLM 동작 확인용 (2026-10-25)
- [x] ~~스텁으로~~ 메인 큐와 DLQ 전송 확인: 스텁 없이 실제 크롤러로 확인. DLQ 경로는 2026-11-04에 8만 자를 넘는 기사가 잘려서 전송됨 (GitHub 이슈 #28, 2026-11-16)
- [x] 피드 목록 확정: `rss-list/feeds.csv` 하나로 합침. `include` 60개, 제외 22개는 `note`에 사유 (PR #12, 2026-10-25)
- [x] 피드 파싱: RSS/Atom 항목 목록. `fetch_feed.py` 대신 `feedparser` 사용 (PR #12, 2026-10-25)
- [x] 본문 수집과 plain text 정제: 피드 본문 1,500자 미만이면 기사 페이지에서 `trafilatura`로 추출, 500자 미만은 버림 (PR #12, 2026-10-25)
- [x] URL 정규화와 `article_id` 계산, 8만 자 자르기, JSON Schema 검증 (`common/README.md` 규칙, PR #12, 2026-10-25)
- [x] 8만 자 기준 분기: 이하면 메인 큐, 초과면 잘라서 DLQ. 큐 분기는 Lambda의 `SqsSender` (`crawler/LAMBDA.md`, 2026-10-29)
- [x] 이미 보낸 기사를 다시 보내지 않기: SQLite `seen.db`에 `article_id` 기록 (PR #12, 2026-10-25)
- [x] SQS 전송: Lambda 진입점(`lambda_handler.py`)에서 보내고, 전송에 성공한 뒤에만 DynamoDB에 기록한다. 로컬 CLI는 지금처럼 파일에 쓴다 (2026-10-29)
- [x] 보내지 못한 메시지 보류와 재전송: 전송이 실패하면 메시지 전체를 보류 테이블에 넣고(기록 테이블과 한 트랜잭션), 다음 실행이 피드를 읽기 전에 먼저 보낸다. 한 번 실패하면 그 실행에서는 SQS를 더 부르지 않는다. 보류가 남은 실행은 에러로 끝나 알람 메일이 온다. moto로 큐 URL을 망가뜨려 113건 보류 → 고친 뒤 113건 재전송 확인 (`crawler/LAMBDA.md`, PR #16 리뷰, 2026-10-29)
- [x] Medium 링크의 `?source=rss----...`를 추적 파라미터로 볼지 결정: 그대로 둔다. 결정 기록 2026-10-29 참고 (2026-10-29)
- [x] 실행 주기 정하기 (~~개발 단계는 EC2 cron 또는 systemd timer~~ EventBridge Scheduler의 rate/cron 식, 2026-10-29 변경): `rate(1 hour)`, 피드당 10건. 1시간에 가장 많이 올라오는 피드가 약 8건이다(2026-10-29 측정, `infra/dev/README.md`의 "크롤러 Lambda") (2026-10-29)
- [ ] ~~개발용 EC2에 컨테이너로 배포~~ 개발 단계도 컨테이너 이미지 Lambda로 바꿈. EC2는 최대 절전 중에 cron이 돌지 않고, 인스턴스 역할 권한을 모든 컨테이너가 나눠 받으며, t4g.small 메모리를 백엔드와 나눠 쓴다 (2026-10-29)
- [x] 중복 방지 기록의 DynamoDB 구현: `aws.py`의 `DynamoSeenStore`, `seen.py`와 같은 인터페이스. SQLite `seen.db`는 로컬 실행용으로 남긴다 (2026-10-29)
- [x] Lambda `handler()`와 Dockerfile (람다 Python 3.13 베이스 이미지). PR #12의 크롤러 코드는 고치지 않았다. `crawl_feed()`를 그대로 부르고, 이미지 안에 레포와 같은 디렉터리 구조를 두어 `feeds.csv`와 스키마 경로도 그대로 쓴다. moto(SQS·DynamoDB 흉내)와 런타임 에뮬레이터로 실제 피드에 대해 호출 확인 (`crawler/LAMBDA.md`, 2026-10-29)
- [x] Terraform 작성: `bootstrap/ecr.tf`에 ECR 저장소 `scrolit/dev/crawler`와 Lambda pull용 저장소 정책, `dev/crawler.tf`에 기록용 DynamoDB 테이블(파티션 키 `article_id`, 온디맨드, TTL 없음), Lambda 함수(x86_64, 1024MB, 타임아웃 600초, 비동기 재시도 0, ~~예약 동시성 1~~ 실행이 1분 미만이고 주기가 1시간이라 겹치지 않아 두지 않음), EventBridge Scheduler(기본값 꺼짐), 로그 그룹. `fmt`·`validate` 통과 후 AWS에 적용했고, x86_64 이미지로 갱신해 실제 호출을 확인했다 (`crawler/LAMBDA.md`, 2026-10-29)
- [x] Lambda 실행 역할: 메인 큐와 DLQ에 `sqs:SendMessage`, 기록 테이블에 `dynamodb:GetItem`, `dynamodb:PutItem`, 로그 쓰기 (`dev/crawler.tf`, 2026-10-29)
- [x] 최초 배포와 x86_64 전환 완료: ECR·Lambda·DynamoDB·스케줄·알람을 생성하고, x86_64 이미지 배포와 `deployed` 태그 이동, 실제 호출 2회, Terraform 상태 반영을 확인했다. 호출 결과와 수치는 `crawler/LAMBDA.md`의 "AWS 배포 확인" 참고 (2026-10-29)
- [x] 1시간 스케줄 활성화: 로컬 `terraform.tfvars`의 `crawler_schedule_enabled = true`로 apply했다. 이후 plan에 스케줄 변경이 나오지 않아 반영을 확인했다. git의 기본값은 `false`이므로 tfvars 없이 apply하면 다시 꺼진다 (2026-10-30)
- [x] 스케줄을 켜기 전에 정하기: 메인 큐 보존 기간을 4일에서 14일(최대)로 늘리기로 했다. 크롤러는 보낸 기사를 다시 보내지 않으므로, 요약기가 보존 기간보다 오래 돌지 않으면 그동안 수집한 기사가 사라진다 (`infra/dev/sqs.tf`, PR #19 머지. 2026-10-30 기록 시점에는 apply 전이며 plan에서 `345600 → 1209600`을 확인했다. 2026-11-11에 메인 큐와 결과 큐 모두 1209600초로 반영된 것을 확인)
- [x] 크롤러 이미지 빌드·ECR push·함수 갱신 워크플로 작성: `.github/workflows/deploy-crawler.yml`과 `scripts/deploy-crawler.sh`. 테스트 후 amd64 이미지를 push하고 digest로 함수를 갱신·검증한 다음 `deployed` 태그를 옮긴다. 필요한 ECR·Lambda 권한도 Terraform에 작성했다 (2026-10-30)
- [x] 자동 배포 사용 준비: bootstrap의 IAM 정책 변경 적용 → 워크플로를 main에 반영 → GitHub Actions 실제 실행 결과 확인. PR #17 머지 직후 첫 실행은 bootstrap apply 전이라 ECR push 권한 오류로 실패했고, apply 후 재실행과 PR #19 머지 실행이 성공했다. Terraform 적용은 워크플로에서 하지 않는다 (2026-10-30)
- [ ] ~~첫 배포 후 `feed_error`, `too_short` 집계를 2026-10-25 실행 결과와 비교 (AWS IP 대역 차단 여부)~~ 집계 비교 대신 Lambda 로그 14일 치 분석과 로컬 재현으로 확인. `page blocked`의 약 98%인 Fast Company는 로컬에서도 403이라 AWS IP 대역이 아닌 자동 요청 차단으로 판단. 나머지 약 2%는 로컬에서 재현하지 않음 (GitHub 이슈 #44, 2026-11-22)
- [x] 차단 응답 집계: 피드·기사 페이지가 HTTP 401·403·429·451로 거부된 건수를 `feed_blocked`·`page_blocked`로 세고 EMF 메트릭 `FetchBlocked`와 대시보드 그래프로 표시. 응답 코드만으로는 IP 차단과 User-Agent 차단을 구분하지 못하므로, 걸린 사이트는 로컬에서 다시 받아 확인한다 (`crawler/LAMBDA.md`, PR #19 머지·이미지 배포. 대시보드 그래프는 2026-11-11 apply 확인, 2026-10-30)
- [x] 실행 추적: 보낸 기사마다 `sent to main: <URL>` INFO 로그, 기사 페이지 실패는 모두 WARNING. 대시보드에 실행 요약 표(Run summaries)와 요약·보낸 기사·WARNING·ERROR·타임아웃을 모은 표(Run log)를 추가하고 메트릭 그래프 6개를 3×2로 배치 (PR #19 머지, 3×2 배치는 `feat/crawler-e2e`의 `3bc768b`. 대시보드는 2026-11-11 apply 확인, 2026-10-30)
- [x] 집계 키 17개와 키 사이의 관계를 `crawler/RUN_GUIDE.md`의 "집계 키"에 정리 (PR #19, 2026-10-30)
- [ ] (추후 결정) 크롤러가 아예 실행되지 않을 때의 알람(`Invocations` 0). 지금 알람은 실행 후 실패만 잡으므로 스케줄이 꺼지면 알 수 없다 (2026-10-30 제안)
- [x] 메인 큐 가장 오래된 메시지 알람: 1일 이상이면 DLQ 알람과 같은 토픽으로 메일. 만료 경고뿐 아니라 요약기 호스트·vLLM·액세스 키 장애를 잡는 용도라 7일이 아니라 1일로 잡았다 (`infra/dev/sqs.tf`의 `news_old`, 2026-11-11 apply 확인, 2026-11-01)
- [x] `infra/dev/README.md`의 큐 권한 표 갱신, 쓰는 곳이 없어진 EC2 인스턴스 역할의 `SendMessage` 정책 제거(인스턴스 위 모든 컨테이너가 받는 권한이라), `crawler/README.md` 자격증명 표의 "개발용 EC2" 행 삭제 (2026-10-29)

### 4. 요약기 (`poller/`)

- [x] vLLM 주소를 환경 변수 `VLLM_BASE_URL`로 받기 (2026-10-25)
- [x] long polling으로 메시지 받기, 두 스키마로 검증 (2026-10-25)
- [x] 받기 전에 vLLM `/health` 확인, 죽어 있으면 받지 않기 (2026-10-25)
- [ ] ~~`article_id` 중복 검사 (이미 있으면 메시지 삭제 후 건너뛰기)~~ 요약기가 DB를 볼 수 없게 되어 저장 쪽 UNIQUE 조건으로 옮김 (2026-10-25)
- [x] vLLM 호출과 요약 프롬프트: JSON schema로 출력 강제 (2026-10-25)
- [ ] ~~컨텍스트를 넘는 본문은 토큰 단위로 잘라 앞부분만 요약~~ 8만 자 초과 기사와 처리를 맞추려고 DLQ로 보내기로 바꿈 (2026-10-26)
- [x] 모델 컨텍스트를 넘는 본문은 요약하지 않고 DLQ로 (visibility 0, 3번 받으면 SQS가 옮김). 결과 스키마에서 `input_cut`, `input_char_count` 제거 (2026-10-26)
- [x] 백로그 큐 분리: 메인 큐에 밀린 기사를 `news-crawled-backlog`로 옮기는 `poller/scripts/move_to_backlog.py`, 큐와 만료 이틀 전 알람, poller 읽기 권한 (`infra/dev/sqs.tf`, apply 2026-12-06). 2026-11-25 몰림분을 포함한 5,659건을 옮겼다 (2026-12-06, 2026-12-19에 백로그 큐·알람·스크립트 제거)
- [ ] ~~백로그 5,659건 처리~~ OpenRouter Lambda로 처리 가능한 상태이나, 현재 실사용자가 없어 비용 대비 효용이 적다고 판단해 5,659건을 요약하지 않고 큐를 비웠다(#64, 2026-12-19). RunPod 4종(`RTX PRO 4500`, `A40`, `L40S`, `RTX 4090`)·AWS EC2 Spot 실측 및 OpenRouter 채택·Lambda 구성(`SummaryBackend`, `Dockerfile.lambda`, `infra/dev/summarizer.tf`, PR #80)은 완료했다(2026-12-07)
- [ ] ~~결과 저장 (DB 테이블 확정 필요, 5번)~~ 결과 큐로 보내고 저장은 Lambda가 맡기로 바꿈 (2026-10-25)
- [x] 결과를 `news-summarized` 큐로 전송, 요약 결과 스키마 v1 (2026-10-25)
- [x] 성공 시 전송 후 `DeleteMessage`, 실패 시 visibility 30초·60초 백오프, 잘못된 메시지는 0 (2026-10-25)
- [x] `compose.yml`로 vLLM과 함께 실행, `--file` 모드로 요약 확인 (2026-10-25)
- [x] pytest 단위 테스트 30개: 가짜 SQS 클라이언트와 가짜 vLLM으로 메시지 검증, 토큰 예산 경계, 실패별 visibility 값, 전송 후 삭제 순서 확인. AWS와 GPU 없이 실행 (`poller/README.md`의 "테스트", 2026-10-26)
- [x] 의존성을 uv로 관리: `pyproject.toml`과 `uv.lock`으로 간접 의존성까지 고정, 이미지는 builder 단계에서 `uv sync --locked --no-dev`로 설치하고 `.venv`만 복사 (2026-10-29)
- [x] SQS 호출이 실패해도 반복을 이어 가기(10초 뒤 재시도), compose에 `restart: unless-stopped` 추가. 테스트 3개 추가 (PR #15 리뷰, 2026-10-29)
- [x] vLLM 이미지 수정: 주석 처리됐던 CUDA toolkit 설치를 되살림. toolkit 없이 gcc 설치와 FlashInfer 샘플러 끄기로 띄우는 방법도 확인했다 (`llm/TROUBLESHOOTING.md`, 2026-10-25)
- [ ] ~~FlashInfer 샘플러를 끌지 결정: 끄면(`VLLM_USE_FLASHINFER_SAMPLER=0`) CUDA toolkit 없이 gcc만으로 이미지가 수 GB 작아진다. 켜 두면 toolkit이 필요하다. 처리 속도와 이미지 크기를 비교해 정한다~~ 모델 서버를 llama.cpp로 바꿔 필요 없어짐 (2026-12-01)
- [x] 요약 모델과 모델 서버 교체: `gemma-4-26B-A4B-it`(Google 공식 QAT Q4_0 GGUF)를 llama.cpp `llama-server`로 띄운다. 모델 파일은 호스트(`/mnt/data/models`)에 두고 컨테이너에 읽기 전용으로 마운트한다. RTX 3070 8GB에 다 들어가지 않아 전문가 가중치는 RAM에 두고 CPU가 계산한다(`--cpu-moe --no-op-offload`). VRAM 2.8GB, 기사 1건 7~10초 (`llm/RUN_GUIDE.md`, 2026-12-01)
- [x] 요약기를 llama-server에 맞춤: 토큰 수는 `/tokenize`의 `content`, 요청당 컨텍스트는 `/props`의 `n_ctx`로 센다. 환경 변수를 `LLM_BASE_URL`, `LLM_MODEL`로 바꾸고 예전 이름도 받는다. 요청 시간 제한을 `LLM_TIMEOUT_SECONDS`로 받는다. compose 서비스 이름을 `vllm`에서 `llm`으로 바꿨다. 테스트 37개 (2026-12-01)
- [x] `news-summarized` 큐, 오래된 메시지 알람, poller 전송 권한 Terraform 작성 (2026-10-25)
- [x] `news-summarized` Terraform apply (2026-11-11 확인)
- [x] 메인 큐 → 요약기 → 결과 큐 연동 테스트 (사용자 확인, 2026-10-30)
- [x] 모델 서버 속도 개선: `--cpu-moe` 대신 `--n-cpu-moe 19`로 30개 층 중 11개 층의 전문가 가중치를 GPU에 둔다. VRAM 2.8GB → 7.3GB, 프롬프트 읽기 132 → 197 토큰/초, 생성 38.8 → 50 토큰/초 (`llm/RUN_GUIDE.md`의 "`--n-cpu-moe` 값 고르기", 2026-12-01)
- [ ] 처리 시간 측정 후 visibility timeout(현재 30분) 재검토. 로컬 RTX 3070에서 짧은 글 2~3초, 8만 자 한국어 5초(Qwen3.5-2B). gemma-4-26B(llama.cpp, `--n-cpu-moe 19`)는 7,549토큰 기사 48초, 3만 토큰 입력 163초 (2026-12-01)
- [ ] 요약 품질 다듬기 (띄어쓰기, 다른 언어 글자 섞임)
- [x] 앞뒤 큐로 본 요약기 그래프: 요약기는 AWS 밖에서 돌아 자기 메트릭이 없으므로, 파이프라인 대시보드 둘째 행에 SQS 기본 지표로 결과 큐 시간당 전송 수(= 요약 성공 수), 메인 큐 시간당 받은 수·지운 수(차이 ≈ 실패한 시도), 메인 큐 대기·처리 중 메시지 수를 그린다 (`infra/dev/pipeline_dashboard.tf`, 2026-11-11 apply 확인, 2026-11-01)
- [ ] [#33](https://github.com/ScrolIT/private/issues/33) 로컬 poller와 모델 서버 로그 수집. 로컬 GPU 호스트의 poller와 llama.cpp(`llama-server`) 로그를 CloudWatch Logs로 보낸다. Jev 인증처럼 프로세스가 예외를 잡아 재시도하는 실패도 집계할 수 있게 한다.
  - [x] `compose.yml`에 Fluent Bit 사이드카를 둔다. 볼륨의 로그 파일을 Fluent Bit가 읽고, 보존 기간은 30일이다. 가짜 CloudWatch 엔드포인트로 회전, 컨테이너 재생성, 강제 종료, 전송 장애 뒤에도 유실과 중복이 없음을 확인했다. 정상 `/health` 요청은 남기지 않는다 (`poller/README.md`의 "로그", 2026-12-23)
  - [x] Terraform 작성: poller와 모델 서버 로그 그룹, 두 그룹으로 한정한 `scrolit-dev-poller` 사용자의 `logs:CreateLogStream`, `logs:PutLogEvents` 권한, 대시보드의 경고 및 오류 로그 표 (2026-12-22)
  - [x] `infra/dev` apply 후 GPU 호스트에서 Fluent Bit를 띄우고 poller 로그 11,900줄이 유실과 중복 없이 들어온 것을 확인 (2026-12-26)
  - [ ] 모델 서버를 다시 쓸 때 `/scrolit/dev/llm`에 로그가 들어오는지 확인
  - poller는 구조화 JSON을 로그 이벤트당 한 줄로 출력한다. SQS 메시지 처리 실패는 수신 시도당 `event=poller_failure` 한 건으로 기록한다. 처리 단계는 `stage`, 알려진 실패 원인은 정해진 `error_code`로 남긴다. Jev 인증 실패는 `JEV_AUTH_FAILED`, 분류하지 못한 예외는 `UNKNOWN`으로 기록한다.
  - 실패 로그에는 발생 시각, 로그 수준, 실행 환경, 처리 단계, 오류 코드와 가능한 경우 HTTP 상태를 남긴다. SQS 실패에는 메시지 ID, 원본 큐와 수신 횟수를 붙인다. 기사 ID는 읽을 수 있을 때만 남긴다. 기사 ID와 메시지 ID는 메트릭 차원에서 제외하고, API 키와 인증 헤더는 로그에 기록하지 않는다.
  - CloudWatch Logs Metric Filter가 `event`와 `error_code`를 기준으로 일치하는 로그마다 커스텀 메트릭에 1을 더한다. Jev 인증 실패와 `UNKNOWN`은 따로 집계한다. 로컬 poller의 EMF 발행 계획은 이 방식으로 대체한다.
  - [x] 정상 처리의 소요 시간과 입력 토큰 수를 `article_processed` 로그에 남긴다. 기존 컨테이너 로그의 성공 1,032건은 p99 663초, 최대 1,198초라 원문 큐의 30분 가시성 제한을 유지한다 (2026-12-22)
  - [ ] 수집을 시작한 뒤 실패한 시도까지 포함한 처리 시간 분포를 Logs Insights로 다시 확인
  - [x] 필터 패턴 검증: Jev 401과 `UNKNOWN`, 다른 알려진 오류, 정상 로그를 넣어 분류와 기존 SQS 재시도를 확인했다. `aws logs test-metric-filter`에서도 각 패턴이 의도한 실패만 찾았다 (2026-12-22)
- [ ] [#87](https://github.com/ScrolIT/private/issues/87) 요약 런타임 오류 Metric Filter와 알람. 로컬 poller와 요약 Lambda의 인증 실패를 분리하고 첫 실패부터 긴급으로 알린다. poller 종료는 기존 원문 큐 적체 알람으로 간접 감지한다.
  - [x] 요약 Lambda가 `batchItemFailures`로 돌려주는 실패마다 `summarizer_failure` JSON 로그를 한 줄 남긴다 (`poller/README.md`의 "요약 Lambda의 로그", 2026-12-22)
  - [x] Terraform 작성: Metric Filter 4개, 인증 실패 알람 3개, 대시보드 그래프 3개 (`infra/dev/runtime_errors.tf`, 2026-12-22)
  - [x] 실제 Lambda 런타임과 `Poller`가 출력한 로그로 `aws logs test-metric-filter`를 실행해 네 패턴이 서로 겹치지 않음을 확인 (2026-12-22)
  - [x] `infra/dev` apply, 요약 Lambda 이미지 배포 (2026-12-26)
  - [ ] 로컬과 Lambda의 인증 실패를 각각 재현해 해당 알람만 울리고 약 30분 뒤 복귀하는지 확인
  - [ ] 로그 표본을 보고 `UNKNOWN` 알람의 평가 구간, 임계값, 등급 결정
- [ ] [#81](https://github.com/ScrolIT/private/issues/81) 모든 알람을 incident.io와 Slack으로 일괄 전환하고 이메일 알림 폐지. 절차는 [전환 런북](../infra/dev/README.md#incidentio-일괄-전환-런북)에 있다.
  - [x] Terraform 작성: incident.io 전용 SNS 토픽과 HTTPS 구독, 알람 15개의 `ALARM`과 `OK` 연결, 이메일 토픽과 구독 제거 (`infra/dev/alerting.tf`, 2026-12-23)
  - [x] 새 토픽과 구독만 먼저 적용하고 시험 메시지로 알림 생성, 자동 해제, Incident 생성을 확인 (2026-12-26)
  - [x] 일괄 전환 apply. #87도 함께 적용했다. 폴백 규칙과 매핑 상태가 전환 전과 같음을 확인 (2026-12-26)
  - [ ] 남은 시험: 알람 이름별 채널, 재호출, `Snooze`, `OK` 뒤 Incident 유지 ([전환 기록](../infra/dev/README.md#전환-기록-2026-12-26))
  - [ ] 전환 전부터 `ALARM`이던 알람을 incident.io 수신 목록과 대조해 등록

### 5. 저장 구조 (팀 협의)

- [ ] ~~`news` 테이블 확장안(`article_id`, `url`, `content`, `status` 등)을 ERD 담당에게 전달~~ 별도 테이블 대신 `news_card`에 `article_id`를 더하는 V3 마이그레이션으로 바꿈(이슈 #21, 아래)
- [ ] ~~V2 마이그레이션 반영 확인~~ V3 마이그레이션으로 대체(아래)
- [x] `news-summarized` 큐를 읽어 DB에 저장하는 Lambda 작성: `storer/`(Powertools `BatchProcessor`, 메시지마다 내부 API 단건 호출, 실패한 메시지만 보고)와 `infra/dev/news_store.tf`(zip 배포, 이벤트 소스 매핑은 꺼진 채 생성, SSM 토큰 파라미터). 방식 결정: Lambda가 CloudFront를 거쳐 EC2 Spring Boot의 내부 API를 호출하고 Spring이 DB에 넣는다. 결정 기록 2026-10-30 참고. apply 완료 (2026-10-31, apply는 2026-11-11 확인)
- [x] 저장 Lambda apply → SSM 토큰 값 넣기 → 백엔드 API 배포 후 curl 확인 → 매핑 켜기 (`infra/dev/README.md`의 "요약 결과 저장 Lambda"). 크롤러 → 요약기 → 저장 → 프론트 피드까지 이어지는 것을 확인했다 (사용자 확인, 2026-11-11)
- [x] Spring 내부 API(백엔드 담당, GitHub 이슈 #21): 단건 `POST /internal/news`(경로 제안), 본문은 결과 메시지 그대로, 새 기사 201·이미 있으면 200, 토큰은 SSM Parameter Store에서 읽어 헤더로 검사 (2026-10-31 결정, PR #24 머지 2026-11-02)
- [x] 저장 API 헬스 체크(백엔드 담당, GitHub 이슈 #21에 추가): 인증 없는 `GET /api/health/news-store`, 저장 API가 있고 SSM 토큰이 `unset`이 아니면 200, 아니면 503. 본문에 토큰이나 내부 상태를 넣지 않는다. `wake-dev.yml`이 매핑을 켤지 이것으로 정한다 (2026-11-01, PR #24 머지 2026-11-02)
- [x] V3 마이그레이션(백엔드 담당, GitHub 이슈 #21): `news_card.article_id CHAR(64)` UNIQUE, null 허용. 매핑 결정: `category_id`는 `tech` 고정, `source_type`은 `blog` 고정, `key_points` → `summary_line1~3`, 원문 발행일이 없으면 `crawled_at`, 원문 URL은 `news_source_link`(`original`). 요약 문단과 본문은 저장하지 않음 (2026-10-31 결정, `V3__news_card_article_id.sql`, PR #24 머지 2026-11-02)
- [x] 개발 EC2를 끄고 켤 때 이벤트 소스 매핑도 함께 끄고 켜기: `hibernate-dev.yml`은 재우기 전에 끄고, `wake-dev.yml`은 `/api/health/db`가 200이 된 뒤 저장 API 헬스 체크 `/api/health/news-store`가 200일 때만 켠다(2026-11-01에 리포지토리 변수 `NEWS_STORE_ENABLED` 조건에서 바꿈). 권한은 `news_store.tf`가 인스턴스 전원 역할에 붙인다 (2026-10-31)
- [x] 결과 큐 visibility timeout 확인: 300초가 함수 타임아웃(45초)의 6배 이상이라 그대로 둔다 (2026-10-31)
- [x] 결과 큐 메시지 수 그래프와 대시보드 재배치: `news-summarized`의 대기(`ApproximateNumberOfMessagesVisible`)와 처리 중·재시도 대기(`ApproximateNumberOfMessagesNotVisible`)를 메인 큐 그래프와 같은 방식(5분 최댓값)으로 그린다. 나이 알람(1일)만으로는 밀린 건수를 알 수 없었다. 인스턴스가 자는 동안 매핑이 꺼져 대기 수가 오르고, 깨운 뒤 줄어드는 것이 정상이다. 함께 대시보드를 큐별 행으로 다시 배치했다: 1행 DLQ 2개, 2행 결과 큐(메시지 수, 나이, 시간당 전송 수), 3행 메인 큐(메시지 수, 나이, 시간당 받은 수·지운 수). 1행 빈 칸은 투명 텍스트 위젯으로 채워 콘솔이 아래 그래프를 끌어올리지 않게 한다. 두 큐를 함께 그리던 나이 그래프는 큐별로 나누고 각자 알람 기준선만 그린다 (`infra/dev/pipeline_dashboard.tf`, 2026-11-11 apply 확인, 2026-11-02)
- [ ] 저장 Lambda 메트릭(GitHub 이슈 #27): 백엔드 내부 API(이슈 #21)가 배포된 뒤 아래를 모두 추가하고, 쓰면서 필요 없는 것을 줄인다. 그래프는 파이프라인 대시보드(`infra/dev/pipeline_dashboard.tf`)에 행으로 더한다. Lambda `Errors`는 쓰지 않는다. `ReportBatchItemFailures`에 `raise_on_entire_batch_failure=False`라 저장이 모두 실패해도 0이다 (2026-11-01 제안)
  - [ ] Lambda 기본 메트릭 `Invocations`, `Duration`: 코드 수정 없이 대시보드에 그래프만 추가
  - [ ] 이벤트 소스 매핑 메트릭 `PolledEventCount`, `DeletedEventCount`, `FailedInvokeEventCount`: `news_store.tf`의 매핑에 `metrics_config { metrics = ["EventCount"] }`를 켠다. AWS provider 6.65.0이 이 블록을 지원하는 것은 확인했다. 그룹 단위로 켜져 `InvokedEventCount`, `FilteredOutEventCount`도 나오지만 쓰지 않는다. `FailedInvokeEventCount`는 호출 자체가 안 된 경우(함수 삭제, 권한 문제)를 잡는 유일한 메트릭이고, 함수 오류와 부분 실패도 포함하므로 `Errors`, `StoreFailed`와 함께 본다. 부분 실패를 실패한 메시지만 세는지는 apply 뒤 확인한다 (2026-11-11 결정, GitHub 이슈 #27)
  - [ ] EMF 메트릭: `handler.py`에서 Powertools 레이어의 `Metrics`로 보낸다(의존성 추가 없음, `cloudwatch:PutMetricData` 권한 불필요). 아래 표 참고
  - [ ] `StoreFailed`에 알람을 걸어 DLQ 알람과 같은 토픽으로 보낸다

  | EMF 메트릭 | 계산 | 알 수 있는 것 |
  | --- | --- | --- |
  | `Stored` | 201 응답 수 | 실제로 새로 저장된 기사 수 |
  | `StoreFailed` (차원 `Reason`: `4xx`, `5xx`, `network`) | 실패 응답과 네트워크 예외 | 401·403은 토큰, 5xx는 백엔드, `network`는 인스턴스가 꺼졌거나 CloudFront 문제 |
  | `ApiLatency` | `post()` 소요 시간(ms) | 저장기에서 본 내부 API 응답 시간 |
  | `EndToEndLatency` | 저장 시각 − `article.crawled_at` | 크롤링부터 저장까지 걸린 시간. 파이프라인 전체 신선도 |
  | `SummaryToStoreLatency` | 저장 시각 − `summarization.summarized_at` | 결과 큐 대기와 저장 시간. `EndToEndLatency`에서 빼면 요약까지 걸린 시간 |
  | `DlqBound` | 실패했고 `ApproximateReceiveCount`가 3 이상인 건 | 이번 실패로 DLQ에 갈 건수. "출처별 DLQ 유입 수"(1절)의 저장기 몫. 결과 DLQ로 간다([DLQ 분리 설계](#dlq-분리-설계)) |

  - 메트릭 이름은 크롤러의 `metrics.py`처럼 한곳에 상수로 모은다. EMF는 이름을 검사하지 않아 코드와 알람의 이름이 어긋나도 오류 없이 알람만 비게 된다.
  - `Stored`, `StoreFailed`는 호출마다 0을 포함해 함께 보낸다. 안 보내면 "실패 0건"과 "실행 안 됨"을 구분할 수 없다.
  - 200(이미 있는 `article_id`)은 성공으로 처리하되 메트릭으로 따로 세지 않는다. 처음 계획한 `Duplicate`는 뺐다 (2026-11-11 결정)
  - `article_id`, HTTP 상태 코드, 받은 횟수는 차원이 아니라 속성으로 넣는다. 메트릭 비용을 늘리지 않고 Logs Insights로 실패 건을 기사 단위로 찾을 수 있다.

### 6. prod 전환

- [x] 크롤러 실행 방식 결정: 개발과 prod 모두 컨테이너 이미지 Lambda (아래 "크롤러 실행: 컨테이너 이미지 Lambda", 2026-10-29). 구현 항목은 3절
- [ ] prod 크롤러를 개발 함수와 분리할지 결정 (아래 "prod용 큐 분리 여부"와 함께. 큐를 나누면 함수와 기록 테이블도 나눈다)
- [ ] 온프레미스 장비에서 GPU passthrough(VFIO) 가능 여부 확인 (막히면 VM 안에서 모델 서버를 돌릴 수 없으므로 가장 먼저)
- [ ] VM 생성 (QEMU/KVM, libvirt)과 NVIDIA 드라이버, NVIDIA Container Toolkit 설치
- [ ] 단일 노드 k8s 배포판 선택 (k3s / MicroK8s / kubeadm)
- [ ] NVIDIA device plugin 설치, 파드에서 `nvidia.com/gpu` 요청 확인
- [ ] 모델 서버 Deployment + Service, 요약기 Deployment 작성. 모델 파일은 이미지에 넣지 않으므로 볼륨으로 마운트한다
- [ ] 요약기 prod 자격증명 방식 결정 (IAM 사용자 키 / IAM Roles Anywhere / OIDC 연동, 아래 "poller prod 자격증명 후보")
- [ ] prod용 큐 분리 여부 결정 (지금 큐는 `stage = dev`)

### 7. 모델 서버 장애·적체 시 대체 경로 (OpenRouter Lambda)

- [x] 요약기 백엔드 추상화(`SummaryBackend`: `LlamaServerBackend` / `OpenRouterBackend`)와 SQS 이벤트 소스 매핑용 `poller/lambda_handler.py`·`Dockerfile.lambda`·`infra/dev/summarizer.tf` 작성 (`backlog`·`fallback` 매핑 모두 기본값 꺼짐, `batch_size = 1`, 2026-12-07)
- [ ] ECR push, `infra/bootstrap`·`infra/dev` `terraform apply`, `put-openrouter-api-key.sh`로 키 등록 후 백로그·장애 대체 동작 확인
- [ ] (추후) 메인 큐 적체 알람(`ApproximateNumberOfMessagesVisible` / `ApproximateAgeOfOldestMessage`)에 따른 `summarizer_fallback` 매핑 자동 켜기/끄기
- 별도 `news-fallback` 큐 대신 기존 `news-crawled`에 꺼진 이벤트 소스 매핑을 붙여 두고, 로컬 GPU 장애·포화 시에만 켠다(`news-crawled-backlog`와 `summarizer_backlog` 매핑은 2026-12-19 제거). 평소에 꺼 두어 로컬 GPU가 살아 있을 때 불필요한 OpenRouter 과금을 막는다.

### 8. CI/CD (요약기, 저장 Lambda)

2026-11-01에는 크롤러만 `main` push 뒤 테스트와 배포가 자동으로 실행됐다. 요약기와 저장 Lambda는 로컬에서 테스트하고, 각각 로컬 `docker compose build`와 `terraform apply`로 배포했다. 이 상태에서 PR 검사와 배포 자동화를 도입하기로 했다.

- [x] 저장 Lambda와 크롤러의 테스트 의존성을 요약기와 같은 uv 방식으로 전환했다. 각 `pyproject.toml`과 `uv.lock`으로 의존성을 관리하고 크롤러 배포 워크플로의 테스트 단계도 같은 잠금 파일을 사용한다 (2026-11-17, `1df3a0d`).
- [x] [PR CI 워크플로](../.github/workflows/test-summary-pipeline.yml)를 구현했다. PR을 열거나 새 커밋을 push하면 변경 경로에 해당하는 검사 결과를 PR에 표시한다. 같은 PR의 이전 실행은 취소한다 (2026-11-17, `9e4d3bb`, [이슈 #29](https://github.com/ScrolIT/private/issues/29)).
  - `summary-pipeline/poller/**`, `summary-pipeline/storer/**`, `summary-pipeline/crawler/**`가 바뀌면 해당 컴포넌트에서 `uv run --locked --python 3.13 python -m pytest -q`를 실행한다.
  - `rss-list/feeds.csv`와 `scripts/deploy-crawler.sh` 변경은 크롤러 테스트를 실행한다. CSV 검사는 실제 목록을 읽고, 기사 수집 로직은 테스트용 HTTP 응답으로 검증한다.
  - `summary-pipeline/common/**`가 바뀌면 세 컴포넌트를 모두 검사하고, PR 워크플로 파일이 바뀌면 세 컴포넌트와 Terraform 검사를 모두 실행한다.
  - `infra/**`가 바뀌면 `terraform fmt -check -recursive infra`를 실행한다. `infra/bootstrap`과 `infra/dev`를 `terraform init -backend=false -input=false -lockfile=readonly`로 초기화한 뒤 각각 `terraform validate`를 실행한다.
- [x] 로컬에서 변경 경로별 작업 선택, 세 컴포넌트의 테스트 109개(요약기 33개, 저장기 21개, 크롤러 55개), 두 Terraform 구성의 포맷과 검증을 확인했다 (2026-11-17).
- [ ] 실제 테스트 PR에서 변경 경로별 작업 선택과 GitHub Actions 결과 표시를 확인한다.
- [ ] 저장 Lambda CD를 활성화한다. [이슈 #30](https://github.com/ScrolIT/private/issues/30)
  - [x] #27과의 작업 순서를 확정했다. 실패 로그와 EMF 메트릭 변경이 [PR #36](https://github.com/ScrolIT/private/pull/36)으로 먼저 머지됐다.
  - [x] [저장 Lambda 배포 워크플로](../.github/workflows/deploy-news-store.yml)를 구현했다. `main`에서 저장기 경로나 워크플로 파일 변경이 push되면 `pytest` 후 `handler.py` 한 파일을 ZIP으로 올리고, 함수 상태와 업로드한 ZIP의 SHA-256을 확인한다 (2026-11-17).
  - [x] Terraform은 초기 ZIP과 함수 설정을 관리하고, GitHub Actions는 이후 코드 업데이트를 맡는다. `news_store.tf`에 `ignore_changes = [filename, source_code_hash]`를 추가했다 (2026-11-17).
  - [x] `bootstrap/app_deploy_role.tf`에 저장 Lambda 함수 ARN으로 제한된 `lambda:UpdateFunctionCode`, `lambda:GetFunction`, `lambda:GetFunctionConfiguration` 권한을 추가했다 (2026-11-17).
  - [ ] 첫 자동 배포 전에 운영자가 `infra/bootstrap`에서 `terraform apply`로 IAM 변경을 반영한다.
  - [ ] 첫 실행이 성공하면 `infra/dev`에서 `terraform plan`을 실행해 배포된 함수 코드가 유지되는지 확인한다.
- [ ] 요약기 CD: 실행 위치에 따라 방식이 다르다
  - [ ] 이미지 저장소: main push에 테스트 후 요약기 이미지를 빌드해 올린다. ECR(`bootstrap/ecr.tf`에 `scrolit/dev/poller` 추가)과 GHCR 중 정한다. ECR이면 `scrolit-dev-poller`에 pull 권한(`ecr:GetAuthorizationToken`, `ecr:BatchGetImage`, `ecr:GetDownloadUrlForLayer`)이 필요하다
  - [ ] dev(로컬 GPU 호스트): GitHub Actions가 호스트에 닿을 수 없으므로 호스트가 당겨 온다. `compose.yml`이 빌드 대신 이미지를 받게 바꾸고 `docker compose pull && docker compose up -d`로 갱신한다(수동, 또는 호스트의 주기 작업)
  - [ ] prod(온프레미스 k8s): 역시 밖에서 밀어 넣을 수 없으므로 끌어오는 방식(Argo CD 등 GitOps, 또는 self-hosted runner)으로 정한다. 6절의 k8s 구성과 함께 정한다
  - [ ] ~~(함께 검토) vLLM 이미지(`llm/Dockerfile`): CUDA toolkit을 포함해 수 GB라 GitHub 호스티드 러너의 디스크(약 14GB)로 빌드가 어려울 수 있다. 4절의 FlashInfer 샘플러 결정(toolkit 제거 시 수 GB 감소)과 함께 본다~~ llama.cpp 릴리스 빌드로 바꿔 이미지가 약 2.2GB가 됐고, 모델 파일은 이미지에 넣지 않는다 (2026-12-01)

### 모델을 바꾸거나 최적화할 때

요약기가 본문을 받아들이는 기준은 두 가지이고 서로 별개다. 크롤러의 **8만 자 상한**(글자 수)과 요약기의 **모델 컨텍스트 상한**(토큰 수)이다. 모델 컨텍스트 상한은 모델 서버의 요청당 컨텍스트(llama-server `--ctx-size`를 `--parallel`로 나눈 값)에서 출력 토큰과 프롬프트 여유분을 뺀 값이라, 아래를 바꾸면 8만 자 상한이 그대로여도 DLQ로 가는 기사가 늘거나 준다. 자세한 내용은 `common/README.md`의 "모델 컨텍스트 상한".

- [ ] 모델 교체, `--ctx-size` 축소(메모리 최적화)나 `--parallel` 증가, `SUMMARY_MAX_TOKENS` 변경 시 후보 기사의 토큰 수를 다시 재고 DLQ로 갈 비율 확인. gemma로 바꾼 뒤 실제 기사로는 아직 재지 않았다 (2026-12-01). thinking을 켜며 `SUMMARY_MAX_TOKENS`를 8192로 올려 예산이 21,760토큰(한국어 약 4만 6천 자)으로 줄었으니 다시 잰다 (2026-12-05)
- [ ] 그 결과로 8만 자 상한도 다시 검토 (현재 `gemma-4-26B-A4B` 기준 한국어 8만 자 ≈ 37,900 토큰으로 예산(스키마 v2 기준 30,464)을 넘고, 한국어는 약 6만 4천 자부터 넘는다. 이전 `Qwen/Qwen3.5-2B`는 33,333 토큰)

### 크롤러 실행: 컨테이너 이미지 Lambda

크롤러는 짧게 돌고 끝나는 주기 작업이다(2026-10-29 실측: 피드 60개, 피드당 2건, 20초). 9/16 설계는 EventBridge + ECS Fargate였으나, 개발과 prod 모두 컨테이너 이미지 Lambda로 정했다(2026-10-29). 아래는 prod 기준으로 비교한 내용이다. 중복 방지 기록은 DynamoDB로 옮기고, 크롤러 로직(`extract.py`, `fetch.py`, `message.py`)은 그대로 쓴다.

| | ECS Fargate (9/16 설계) | 컨테이너 이미지 Lambda (채택) |
| --- | --- | --- |
| 실행 | EventBridge → ECS RunTask | EventBridge Scheduler가 직접 호출 |
| 제한 | 없음 | 15분. 지금 20초라 여유가 크다 |
| 네트워크 | 퍼블릭 서브넷과 퍼블릭 IP 설정 필요 (NAT 없음) | VPC 밖에서 실행하면 설정 없이 인터넷 접근. DB에 붙지 않으므로 VPC가 필요 없다 |
| 추가로 둘 것 | 클러스터, 태스크 정의 | 비동기 재시도 0 (실패한 실행을 곧바로 다시 하지 않음) |
| 이미지 | ECR | ECR. 람다 Python 베이스 이미지(arm64) |

- 코드: PR #12의 크롤러 코드는 고치지 않고, `lambda_handler.py`와 `aws.py`를 더했다. 로컬 CLI는 그대로 쓴다(`crawler/LAMBDA.md`).
- zip 대신 이미지를 쓰는 이유: `trafilatura`와 `lxml`의 네이티브 의존성을 Dockerfile에서 arm64로 그대로 설치할 수 있고, 크기 제한이 10GB라 여유가 크다.
- 개발 단계도 Lambda로 하는 이유: 처음 계획한 개발 EC2 컨테이너는 최대 절전 중에 cron이 돌지 않고, 인스턴스 역할 권한을 백엔드 컨테이너도 받으며, t4g.small(2GB) 메모리를 Spring·PostgreSQL과 나눠 쓴다. 개발과 prod의 배포 경로도 하나로 줄어든다.
- Lambda는 AWS 공용 IP 대역에서 나가는 요청이라 일부 사이트가 더 자주 막을 수 있다. 첫 배포 후 `feed_error`, `too_short` 집계를 2026-10-25 실행 결과와 비교한다.

### poller prod 자격증명 후보

개발 단계는 IAM 사용자 `scrolit-dev-poller`의 장기 액세스 키를 쓴다. prod(VM 안 k8s)에서는 장기 키를 없애는 아래 두 방법을 검토한다. 어느 쪽이든 poller 코드는 boto3의 기본 자격증명 탐색에 맡겨 두면 바꿀 필요가 없다.

**IAM Roles Anywhere** (X.509 인증서 → 임시 자격증명)

- 동작: AWS에 신뢰할 CA 인증서를 trust anchor로 등록하고, 큐 권한을 가진 IAM 역할과 profile을 만든다. VM(또는 파드)에는 그 CA가 서명한 인증서와 개인키를 둔다. `aws_signing_helper`를 SDK의 `credential_process`로 설정하면 인증서로 1시간짜리 임시 자격증명을 받아 온다.
- CA: openssl 등으로 직접 만든다. AWS Private CA는 월 수백 달러라 맞지 않는다. Roles Anywhere 자체는 무료다.
- 장점: 장기 키가 없다. 인증서는 만료일이 있고, 서명 요청만 통하므로 유출 시 위험이 장기 키보다 작다. VM이든 k8s든 같은 방식으로 쓴다.
- 단점: CA와 인증서를 직접 관리해야 한다(발급, 만료 전 교체, 폐기). 인증서와 개인키도 결국 VM 안의 비밀이다. k8s에서는 Secret으로 넣고 signing helper를 사이드카나 이미지에 포함해야 한다.
- 할 일: CA 생성과 보관 위치, 인증서 유효 기간과 교체 방법, Terraform으로 trust anchor·profile·역할 작성

**OIDC 연동** (k8s 서비스 계정 토큰 → `AssumeRoleWithWebIdentity`)

- 동작: k8s API 서버가 발급하는 서비스 계정 토큰(JWT)을 AWS가 믿도록, 클러스터의 OIDC issuer를 IAM OIDC provider로 등록한다. 역할의 trust policy에서 `sub`(예: `system:serviceaccount:<namespace>:poller`)를 제한한다. 파드에 projected service account token을 마운트하고 `AWS_ROLE_ARN`, `AWS_WEB_IDENTITY_TOKEN_FILE`을 주면 SDK가 알아서 임시 자격증명을 받는다. EKS의 IRSA를 직접 구성하는 셈이다.
- 필요 조건: AWS STS가 issuer의 discovery 문서(`/.well-known/openid-configuration`)와 JWKS를 인터넷에서 읽을 수 있어야 한다. 온프레미스 클러스터는 이 두 파일을 S3 등 공개 위치에 올리고 API 서버의 `--service-account-issuer`를 그 주소로 맞춘다.
- 장점: 인증서나 키 같은 비밀을 따로 두지 않는다. 토큰은 k8s가 자동으로 짧게 발급하고 교체한다. 서비스 계정 단위로 권한이 나뉜다.
- 단점: k8s 위에서만 쓸 수 있다(VM 안 컨테이너 단계에서는 못 쓴다). API 서버 설정을 바꿔야 하고, 서명 키를 교체하면 공개한 JWKS도 갱신해야 한다. 단일 노드 배포판(k3s, MicroK8s)에서 issuer 설정이 되는지 확인이 필요하다.
- 할 일: 고른 k8s 배포판에서 issuer 변경 가능 여부 확인, discovery 문서 공개 위치 결정, Terraform으로 OIDC provider와 역할 작성

| | IAM Roles Anywhere | OIDC 연동 |
| --- | --- | --- |
| 비밀 | 인증서와 개인키 | 없음 (k8s가 토큰 발급) |
| 쓸 수 있는 곳 | VM, k8s 모두 | k8s만 |
| 직접 관리할 것 | CA, 인증서 교체 | issuer 공개, 서명 키 교체 |
| 비용 | 무료 (자체 CA) | 무료 |

## 결정 기록

| 날짜 | 결정 | 근거 |
| --- | --- | --- |
| 2026-11-01 | 요약기와 vLLM의 로그·메트릭은 `compose.yml`의 CloudWatch agent 사이드카로 보내고, 메트릭은 EMF로 한다 | 둘 다 AWS 밖에서 돌아 CloudWatch에 아무것도 없다. Docker `awslogs` 드라이버는 dockerd에 자격증명을 줘야 해 호스트 전체에 영향을 주고, `PutMetricData`는 로그를 해결하지 못한다. agent 하나로 로그와 메트릭을 함께 보내고 저장 Lambda와 같은 EMF 방식으로 맞춘다. prod(k8s)에서는 Prometheus로 바뀔 수 있다. 2026-12-22 결정에서 poller의 EMF 발행 계획을 대체했다. |
| 2026-11-01 | agent의 로그 쓰기 권한은 별도 IAM 사용자 없이 `scrolit-dev-poller`에 더한다 | agent가 요약기와 같은 호스트에서 같은 `~/.aws` 프로필로 돈다. 관리할 액세스 키를 늘리지 않는다. 권한은 요약기·vLLM 로그 그룹으로 좁힌다 |
| 2026-10-24 | 큐는 Standard 1개 + DLQ 1개 | 순서가 필요 없고, 중복은 `article_id`로 막는다 |
| 2026-10-24 | 본문은 plain text, 8만 자 상한 | 요약 모델 컨텍스트 32767 토큰 기준. 영문 8만 자 ≈ 2만 토큰 |
| 2026-10-24 | 8만 자 초과 기사는 DLQ로 보낸다 | 선정 피드에서는 거의 나오지 않아 크롤러 버그일 가능성이 높다고 판단 |
| 2026-10-24 | 같은 URL은 처음 받은 것만 처리 | 단순함 우선. 본문이 바뀌어도 다시 요약하지 않는다 |
| 2026-10-24 | visibility timeout 30분 | 요약 1건의 처리 시간보다 충분히 길게. 실측 후 재검토 |
| 2026-10-24 | ~~알람 이메일은 `infra/dev/terraform.tfvars`로 넘긴다~~ 2026-12-23에 이메일 설정을 제거했다(#81) | 주소를 저장소에 남기지 않기 위해 |
| 2026-10-24 | 요약기와 vLLM은 별도 파드(컨테이너)로 띄운다 | GPU는 vLLM만 쓰고, 요약기 여러 개가 vLLM 하나를 공유하며, 재시작 영향을 분리 |
| 2026-10-24 | 요약기 prod는 Ubuntu VM(QEMU/KVM) 안 단일 노드 k8s | 9/16 기준 온프레미스 설계와 맞춤 |
| 2026-10-25 | 크롤러는 인스턴스 프로파일, 요약기는 IAM 사용자 액세스 키 | 크롤러는 AWS 안(EC2 → ECS), 요약기는 AWS 밖이라 역할을 쓸 수 없음 |
| 2026-10-25 | IMDS hop limit 2를 Terraform에 명시 | bridge 네트워크 컨테이너가 자격증명을 받으려면 2 이상 필요. AMI 기본값에 기대지 않음 |
| 2026-10-25 | 크롤러는 먼저 쉘 스크립트 스텁으로 만든다 | 지금 목적은 요약기와 vLLM 동작 확인이라 실제 뉴스가 필요 없다. API 서버, Lambda, SSM Run Command는 스텁치고 인프라가 늘어난다 |
| 2026-10-25 | 요약 결과는 DB에 직접 쓰지 않고 `news-summarized` 큐(Standard)로 보낸다 | 요약기는 AWS 밖이라 DB를 외부에 열거나 DB 자격증명을 넘기지 않기 위해. 트래픽은 하루 수백 건이라 이유가 아니다 |
| 2026-10-25 | 결과 큐는 FIFO가 아닌 Standard | FIFO의 중복 제거는 5분 동안만 유효해 결국 DB UNIQUE가 필요하고, FIFO 큐는 Standard DLQ를 쓸 수 없다 |
| 2026-10-25 | vLLM이 죽으면 지금은 메시지를 받지 않는다 | 대체 큐를 소비자 없이 만들면 메시지가 보존 기간 뒤 사라진다. 클라우드 LLM을 붙일 때 대체 큐를 만든다 |
| 2026-10-25 | 요약 출력은 JSON schema(`maxLength` 포함)로 강제한다 | 2B 모델이 같은 말을 반복하다 `max_tokens`까지 가는 경우가 있었다. vLLM이 길이 상한을 지킨다 |
| 2026-10-26 | 모델 컨텍스트를 넘는 본문은 앞부분만 요약하지 않고 DLQ로 보낸다 | 8만 자 초과 기사와 처리를 통일하고, 앞부분만 요약한 결과가 섞이지 않게. 8만 자 상한과 별개 기준이라 모델이나 설정을 바꿀 때 함께 확인한다 |
| 2026-10-29 | poller 의존성은 pip `requirements.txt` 대신 uv로 관리한다 | 직접 의존성만 고정하던 방식으로는 `botocore`, `urllib3` 같은 간접 의존성이 빌드마다 바뀔 수 있었다. vLLM 이미지도 uv를 쓰므로 도구를 맞춘다 |
| 2026-10-29 | DynamoDB에는 피드 목록 대신 크롤러의 중복 방지 기록을 저장한다 | 9/16 설계의 "DynamoDB 수집 목록"은 수집할 피드 목록이었다. 피드 목록은 `rss-list/feeds.csv`로 git에서 관리해 변경 이력과 제외 사유(`note`)를 남기고 이미지에 넣는다. Lambda는 실행이 끝나면 디스크가 사라져 `seen.db`를 쓸 수 없으므로 그 자리를 DynamoDB가 맡는다. 키는 `article_id`이고, 지우면 피드에 남은 옛 글을 다시 수집하므로 TTL은 두지 않는다 |
| 2026-10-29 | 크롤러는 개발과 prod 모두 컨테이너 이미지 Lambda로 돌린다 (prod는 ECS Fargate, 개발은 EC2 컨테이너였던 계획을 바꿈) | 피드 60개를 20초에 처리하는 짧은 주기 작업이라 15분 제한에 여유가 크다. EventBridge Scheduler가 직접 호출하고, VPC 밖에서 실행하면 네트워크 설정이 필요 없으며, 실행 역할로 크롤러만 권한을 받는다. 개발 EC2는 최대 절전 중에 cron이 멈추고 메모리와 권한을 백엔드와 나눠 쓴다. 결과 저장 Lambda와 배포·IAM 방식을 같이 쓴다 |
| 2026-10-29 | Medium 링크의 `?source=rss----...`는 URL과 `article_id`에 그대로 둔다 | 값이 피드마다 하나로 고정되어 있고(2026-10-29 실행에서 Medium 계열 7개 피드 모두 확인), 각 Medium 출판물은 `feeds.csv`에 한 번씩만 있으므로 같은 글은 항상 같은 `article_id`가 된다. 제거하려면 PR #12의 `normalize_url()`과 공통 규칙을 고쳐야 하는데, 크롤러 코드는 고치지 않기로 했다. Medium이 값의 형식을 바꾸면 그 피드의 최근 글이 한 번 다시 수집되어 DB에 중복 행이 생기므로, 그런 일이 보이면 다시 검토한다 |
| 2026-10-29 | 크롤러가 보내지 못한 메시지는 DynamoDB 보류 테이블에 두었다가 다음 실행이 먼저 보내고, 보류가 남은 실행은 에러로 끝내 알람을 보낸다 | 크롤러는 피드마다 최신 10건만 보므로, 기록 없이 두면 새 글에 밀린 기사는 다시 보낼 길이 없다(PR #16 리뷰). SQS 가용성 약속은 리전별 월 99.9%이고 짧은 오류는 boto3 재시도(최대 5번)가 흡수하므로, 여기까지 올라온 실패는 긴 장애나 큐 URL·권한 같은 설정 오류일 가능성이 높다. 설정 오류는 매 실행을 실패시키는데 알람이 없으면 아무도 모른다 |
| 2026-10-30 | 메인 큐 보존 기간을 4일에서 14일(최대)로 늘린다 | 크롤러는 보낸 기사를 다시 보내지 않고, 요약기는 개발 단계에서 로컬 컨테이너라 계속 띄워 두기 어렵다. 4일이면 요약기를 며칠 끄는 것만으로 수집한 기사가 DLQ도 거치지 않고 사라진다. DLQ로 옮긴 메시지는 처음 들어온 시각을 유지하므로 DLQ에 남는 시간은 그만큼 줄어든다 |
| 2026-10-30 | 차단 응답은 HTTP 401·403·429·451로 판단해 `FetchBlocked`로 센다. 503과 응답 없는 오류는 넣지 않는다 | AWS IP 대역 차단 여부를 보려는 것이다. 503과 타임아웃은 일시적 오류와 구분할 수 없다. 응답 코드만으로는 IP 차단, User-Agent 차단, 페이월을 구분하지 못하므로 값이 찍힌 사이트는 로컬에서 다시 확인한다 |
| 2026-10-30 | 요약 결과 저장은 `news-summarized` → Lambda(이벤트 소스 매핑) → CloudFront 경유 Spring 내부 API → PostgreSQL로 한다 | 2026-10-30 작업 세션에서 정했다. Lambda가 EC2에 닿는 길로 VPC 안 Lambda(사설 IP 직접 호출)도 검토했으나 CloudFront 경유로 정했다. 내부 API가 인터넷에 열리므로 공유 토큰 인증이 필요하다 |
| 2026-10-31 | 요약 문단(`summary.summary`)은 요약기가 계속 생성하되 DB에는 저장하지 않는다 | 화면과 API(`docs/api-spec.md`의 F6 "항상 3줄 고정")는 `key_points` 3줄(`summary_line1~3`)만 쓰고, 문단을 보여 주는 곳이 없다. 2026-10-31 작업 세션에서 정했다. 생성을 멈추면 출력 토큰이 줄지만 요약기는 바꾸지 않는다. 문단을 먼저 쓰는 것이 3줄 품질에 영향을 주는지는 측정하지 않았다 |
| 2026-10-29 | 크롤러 ECR 저장소는 백엔드 저장소와 다른 라이프사이클 정책을 쓴다: 태그 없는 이미지만 개수로(최근 3개) 지우고, 배포할 때마다 함수가 쓰는 이미지에 `deployed` 태그를 옮긴다 | Lambda는 ECR에서 이미지를 주기적으로 다시 가져오고, 이미지가 지워지면 함수가 `Failed`가 된다. 새 `latest`를 push하면 함수가 쓰는 이미지는 태그 없는 이미지가 되므로, 백엔드처럼 7일 뒤 지우면 함수 갱신을 빠뜨렸거나 몇 주 호출이 없을 때 크롤러가 멈춘다(PR #16 리뷰) |
| 2026-12-01 | 요약 모델을 `gemma-4-26B-A4B-it`(QAT Q4_0)로, 모델 서버를 vLLM에서 llama.cpp `llama-server`로 바꾼다 | 같은 기사 5건으로 후보 7종을 비교해 gemma가 가장 정확했다(8B급 2종은 인명 오류와 깨진 한국어가 많았다). 26B 모델이 RTX 3070 8GB에 다 들어가지 않는다. llama.cpp는 전문가 가중치를 RAM에 두고 CPU가 계산할 수 있고, vLLM의 CPU 오프로딩은 매 단계 가중치를 PCIe로 옮겨 이 구성에 불리하다고 판단했다. 같은 조건에서 Inkling-2-Mini보다 두 배 이상 빨랐고, 요약기가 보내는 `enable_thinking: false`로 추론이 꺼진다 |
| 2026-12-01 | 모델 파일은 이미지에 넣지 않고 호스트 디렉터리를 컨테이너에 마운트한다 | 모델(13.45GiB)을 바꿔도 이미지를 다시 만들지 않고, 이미지(약 2.2GB)를 가볍게 유지한다 |
| 2026-12-01 | 모델 서버는 `--n-cpu-moe 19`로 앞 19개 층의 전문가 가중치만 RAM에 둔다 | `--cpu-moe`(전부 RAM)일 때 VRAM을 2.8GB만 쓰고 GPU 사용률이 4% 안팎이었다. 11개 층의 전문가를 GPU에 올리니 7,549토큰 기사가 66.8초에서 48.3초로 줄었다. 12개 층(18)은 5% 더 빠르지만 VRAM 여유가 0.5GB뿐이라 0.9GB가 남는 19를 골랐다 |
| 2026-12-03 | 요약 검증의 판정 모델로 OpenRouter Decisions API의 `typesafe/jev-1.14`를 쓰고, 세 줄을 기사당 1회 호출로 함께 판정한다. 점수 0.5 미만이면 미통과 | 고정 기사 30건(QAT Q4_0, thinking 끔, v2 프롬프트로 생성)에서 판정기 6종 중 Jev가 자연 표본 F1(68.2%, 줄마다 호출)과 오류 대조쌍 모두 가장 높았다. 기사당 1회 호출은 줄마다 호출과 대조쌍 재현율(95.0%)이 같고, 오탐률은 10.3%에서 2.9%로 낮다. 대신 자연 표본의 근거 부족 줄 검출은 68.2%에서 40.9%로 떨어진다. 호출 수는 3분의 1(1,000건당 약 $0.030)이다. 선택할 때 이 맞교환은 기록하지 않았고 2026-12-06에 정리했다. 결과와 한계는 `schema-v3-design.md`의 "평가" |
| 2026-12-04 | 기본 양자화를 QAT Q4_0(`--n-cpu-moe 19`)에서 `bartowski/google_gemma-4-26B-A4B-it-GGUF` `Q6_K`(`--n-cpu-moe 24`)로 바꾼다 | 고정 기사 30건 4단계 검증 비교에서 `Q6_K`가 1차 통과 70.0%(21/30, Q4_0 56.7%), 3차 누적 100%(전원 strict, Q4_0 93.3%)로 높았고 1차 지연 중앙값도 21.30초(Q4_0 24.94초)로 더 짧았다. 21.29GiB 기준 RTX 3070 8GB에서는 GPU 전문가 6개 층(`--n-cpu-moe 24`, VRAM 7,373MiB)이 맞는다 |
| 2026-12-05 | 요약 생성에 thinking을 켠다(`PROMPT_VERSION` 4). thinking 토큰 상한은 6,144, `max_tokens`는 8,192로 두고, 모델 컨텍스트 예산은 28,416에서 21,760토큰으로 줄어든다. 프롬프트 문구는 v3 그대로 두고, 모델은 Q6_K를 유지한다 | 고정 기사 6건(Q6_K)에서 thinking 끔에 없던 세부 정보 17개 중 thinking 무제한이 14개, 예산 1,536이 9개를 담았고, 카테고리 오답(10번)이 고쳐졌다. thinking을 끄고 응답 JSON 앞에 생각 칸(메모, 1안, 비판)을 두는 방식은 호출이 30~40초로 빠르지만 세부 정보를 25~27%만 담았고 evidence의 원문 일치가 떨어졌다. thinking 상한은 속도가 아닌 끝나지 않는 thinking을 막는 용도라, 상한 없이 18번 돌렸을 때의 최대(4,225토큰)보다 넉넉하게 잡았다. 호출 1회가 약 110초(끔 약 23초)로 늘어 기사당 약 200초, 시간당 약 18건을 처리한다. 평소 유입(시간당 약 9.4건, 2026-11-22~12-04 CloudWatch)은 감당하지만, 한꺼번에 몰린 백로그는 따로 처리해야 한다. Q8_0과 BF16은 Q6_K보다 체계적으로 낫지 않았고, Q8_0은 prefill과 decode가 각각 약 35%, 15% 느렸다. 수치·예측 표지 규칙을 "도움이 될 때만"으로 낮추고 key_points를 핵심 조치·결과·주장 기준으로 고르게 한 프롬프트도 Q6_K로 7건씩 2회 비교했으나, 출시 예정 기사(Kubernetes v1.38 미리보기)의 `예정` 표지가 두 번 모두 빠지고, 보안 기사의 카테고리가 두 번 모두 `ai`로 바뀌어 v3를 유지한다 |
| 2026-12-06 | 메인 큐에 밀린 기사를 백로그 큐(`news-crawled-backlog`)로 옮겨 따로 처리한다. 새 기사는 메인 큐에서 thinking을 켠 요약기가 받는다 | thinking을 켜면 시간당 약 18건이라 메인 큐의 5,659건(대부분 2026-11-25 21시 한 시간에 들어온 3,348건)을 비우는 데 약 13일이 걸리고, SQS 표준 큐는 순서를 보장하지 않아 그동안 새 기사가 언제 요약될지 알 수 없다. thinking을 끄고 먼저 비우는 방법(약 2일)은 그 기간 요약 품질이 떨어지고 2026-12-09 21시 만료에 일정이 빠듯했다. 다른 큐로 새로 보낸 메시지는 보존 기간 14일이 다시 시작되므로 만료가 약 2026-12-20로 늦춰지고, 그동안 OpenRouter와 RunPod 중 무엇으로 처리할지 비용을 보고 정한다. 이후 같은 몰림도 같은 방법으로 옮긴다 |
| 2026-12-06 | 검증을 통과하지 못한 요약도 보류하지 않고 `unverified`로 저장해, 피드에 별도 처리 없이 노출한다. 피드 SQL에 검증 상태 조건을 더하지 않고, `unverified` 배지로만 구분한다 | #53과 설계 초안은 3차까지 실패하면 `held`로 저장해 피드에서 빼기로 했지만, 구현에서 1~3차 중 가장 나은 시도(`best-of-3`)를 `unverified`로 발행하는 방식으로 바꿨다. 이를 그대로 받아들인다. 고를 요약이 없는 경우(3회 모두 생성·스키마 실패, 검증기 오류)만 SQS 재시도 뒤 DLQ로 가므로, 처리하지 못한 기사는 DLQ에 남고 피드에 나오지 않는다. `held` 상태, 마이그레이션, 보류분 화면이 필요 없다 |
| 2026-12-06 | 요약·검증 분석 데이터는 S3 + Glue Data Catalog + Athena로 모으고, `news_card_verification` 테이블은 백업 후 제거한다. v3 결과 메시지에 선택 필드 `analysis`를 추가하며 `schema_version`은 3을 유지한다 | poller 로그·DB·메시지에 흩어진 분석 데이터를 한 곳에 모으고, 1·2차 실패 시도의 줄·근거·Jev 점수를 남겨 1차 통과율과 오탐·검출률을 분석하기 위함(#63). 저장 Lambda가 API 2xx 응답의 `news_card_id`를 받아 `summarized/v3/dt=YYYY-MM-DD/<article_id>.json`(기사 1건 = 1행 NDJSON)으로 적재한다. 백엔드가 무시하는 분석 전용 선택 필드는 `schema_version`을 올리지 않는 예외를 `common/README.md`에 명시했다 |
| 2026-12-07 | 백로그 5,659건 및 장애·적체 대체 요약 백엔드로 OpenRouter(`google/gemma-4-26b-a4b-it`, BF16, `primeintellect/flex` 우선 + `coreweave/bf16` fallback)를 채택한다 | RunPod Secure 4종(`llama.cpp` `b12887`, `Q6_K`, `n_ctx=32,768`, thinking 켬, 고정 표본 144건)을 실측한 결과: `RTX 4090`(24GB)은 단일 슬롯(`23,210 MiB`)에서 OOM; `RTX PRO 4500`(`$0.72/h`, `p=8`) 정상상태 `310.0 tok/s`(운영 기준 36.1h, `$25.99`, 보수적 `$31.73`); `A40`(`$0.59/h`, `p=12`) `237.0 tok/s`(48.3h, `$28.48` / `$34.57`); `L40S`(`$1.09/h`, `p=12`) `322.2 tok/s`(35.6h, `$38.75` / `$47.01`). MoE 26B 모델은 동시 슬롯이 늘면 스텝당 전체 전문가 가중치를 읽어야 해 메모리 대역폭 한계로 `p=1` 대비 `2.4~2.9x`에서 포화됐다. AWS EC2 Spot(`g6e.2xlarge` `us-west-2` 최저 `$0.586/h` → `$20.85`, 서울 `$1.362/h` → `$48.47`)과 GCP/Vast.ai Spot도 모두 OpenRouter `primeintellect/flex`(단가 `$0.050/$0.180`, 표본 10건 실측 중앙값 20.0s·호출당 `$0.000918`, 5,659건 운영 기준 약 `$8.8~$8.9` / 보수적 `$10.4~$11.4` + Jev `$0.36~$0.42`)보다 1.6~3배 비쌌다 |
| 2026-12-07 | `poller`의 LLM 호출을 `SummaryBackend` ABC(`LlamaServerBackend`·`OpenRouterBackend`)로 추상화하고, 같은 코드베이스로 AWS 컨테이너 이미지 Lambda(`scrolit-dev-summarizer`, `timeout=300s`, `batch_size=1`)를 추가한다 | 프롬프트(`PROMPT_VERSION=5`), v3 검증·재생성 루프, 스키마 검증을 로컬 GPU 워커와 클라우드 대체 워커가 그대로 공유한다. OpenRouter `primeintellect/flex` 1회 호출이 13.5~51.6s(동시 5건 45.0s)라 최악 3회 재생성도 Lambda 15분 한도(설정 300s, 마감 270s) 안에 들어오며, 평상시 `backlog`·`fallback` SQS 매핑을 모두 꺼 두어 로컬 GPU 정상 가동 중에는 추가 OpenRouter 비용이 발생하지 않는다. 메인 큐 fallback 자동 전환은 히스테리시스 ON(`>= 40`, 300s×2) / OFF(`<= 20`, 60s×1) 알람·EventBridge·`fallback_toggle` Lambda 및 `maximum_concurrency=2`로 구성해 피크 초과분만 OpenRouter가 덜어 내고 남은 물량은 로컬 GPU가 이어받도록 했다 |
| 2026-12-19 | 백로그 큐(`news-crawled-backlog`), 만료 알람, `summarizer_backlog` 매핑·SSM 파라미터, `move_to_backlog.py`를 제거하고 메인 큐 자동 fallback과 DLQ(`scripts/redrive-dlq.sh`)로 운영을 단순화한다 | 메인 큐에 OpenRouter Lambda 히스테리시스 자동 fallback(`ON >= 40` / `OFF <= 20`)이 붙어 일반 적체·장애에 별도 백로그 큐가 불필요하고, 실패·격리 기사는 DLQ와 `redrive-dlq.sh`로 처리하기로 결정했다. 기존 5,659건 백로그도 실사용자가 없어 비용 대비 효용이 적다고 판단해 비웠다(#64) |
| 2026-12-21 | [DLQ 분리 설계](#dlq-분리-설계)는 원문과 요약 결과에 전용 DLQ를 하나씩 둔다. 크롤러 전용 큐는 만들지 않는다. | 이번 Jev 키 만료는 원문을 요약하고 검증하는 단계에서 발생했다. 길이 초과도 원문 단계에서 조사하므로 같은 DLQ 안에서 발신 경로와 실패 이유로 구분한다. 저장 실패와는 재처리할 단계가 다르다. |
| 2026-12-21 | ~~기사별 Slack 알림은 원문 DLQ에서 기사 문제로 확인된 건에 한정한다.~~ 2026-12-22 결정으로 기사별 알림은 하지 않는다(#41). 결과 DLQ는 실패 원인을 기록하고 운영 알람으로 대응한다. | 길이 초과는 개별 원문 확인이 필요하다. 저장 경로는 공통 API나 인프라 문제일 가능성이 크다고 판단했다. 같은 장애로 실패한 기사마다 알리면 정작 장애 알림을 놓칠 수 있다. 원인별 발생 비율은 아직 측정하지 않았다. |
| 2026-12-21 | ~~두 DLQ의 원본을 S3 버킷 하나에 보관하고 Athena로 출처, 시각, 원인을 조회한다. 8만 자 초과 본문은 자르기 전에 보관한다.~~ 2026-12-22 결정으로 하지 않는다(#40) | 장애 기간에 영향을 받은 기사를 선별하려면 출처와 시각이 필요하다. 크롤러가 보낸 메시지만 보관하면 잘린 뒷부분을 복원할 수 없다. |
| 2026-12-21 | 이번 장애 수습 후 재처리 cron의 정기 실행을 종료한다. 백로그 복원은 [#86](https://github.com/ScrolIT/private/issues/86)에서 별도로 다룬다. | 12월 19일에는 일반적인 적체를 폴백으로 처리하기로 했다. 이후 대량 일괄 적재와 장애 복구라는 별도 용도가 생겼다. poller가 메인 큐를 먼저 확인하면 과거 기사를 처리하는 동안에도 새 기사에 우선순위를 줄 수 있다. 반대로 지속적으로 새 기사가 들어오면 백로그 처리가 늦어질 수 있다. |
| 2026-12-22 | 결과 큐에 전용 DLQ `news-summarized-dlq`를 만들고, 함께 쓰던 `news-crawled-dlq`는 원문 전용으로 남긴다. 크롤러의 길이 초과 기사는 계속 원문 DLQ로 보내고, 실패한 메시지는 DLQ에 남긴다. DLQ 자동 소비와 S3 보관(#40), 기사별 Slack 알림(#41)은 하지 않는다 ([DLQ 분리 설계](#dlq-분리-설계)) | Jev 키 만료 동안 공유 DLQ가 8건에서 1,223건으로 늘었지만 이미 `ALARM`이라 새 알림이 없었고, 원문과 결과가 섞여 어느 단계의 실패인지 알기 어려웠다. 원문은 다시 요약할지, 결과는 어디까지 저장됐는지 확인하므로 할 일이 다르다. 새 큐를 두 개 만드는 안보다 바꿀 것이 적고 `redrive-dlq.sh`의 자동 멈춤이 유지된다 (#35) |
| 2026-12-22 | [#33](https://github.com/ScrolIT/private/issues/33)에서 로컬 poller는 구조화 JSON 로그를 출력하고 ~~CloudWatch Agent~~ Fluent Bit로 수집한다(2026-12-23 변경). 오류 건수는 후속 작업에서 CloudWatch Logs Metric Filter로 집계한다. | poller는 실패 시도마다 오류 코드를 한 건 남길 수 있어 로그를 조사와 집계에 함께 쓴다. 코드에서 실행별 처리량을 합산해 발행하는 크롤러와 저장 Lambda는 기존 EMF를 쓴다. 수집기는 구성 복잡도가 비슷하고 배포 전이라 전환 비용이 작아, AWS 밖의 구간을 특정 클라우드에 묶지 않는 Fluent Bit로 바꿨다. 저장과 알람은 CloudWatch에 둔다. |
| 2026-12-23 | 알람 15개의 `ALARM`과 `OK`를 incident.io 전용 SNS 토픽 하나로 보내고 이메일 토픽은 제거한다. 새 토픽과 구독을 먼저 적용해 시험한 뒤 알람을 한 번에 옮긴다(#81) | `OK`가 없으면 Alert가 해제되지 않으므로 폴백 ON과 OFF도 둘 다 보낸다. 기존 토픽에 구독만 더하면 시험하는 동안 운영 알람이 섞이고 이메일도 남는다. 폴백 전환은 EventBridge가 직접 받아 이 경로와 무관하다. |
