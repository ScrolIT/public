# dev

개발 서버용 Terraform 구성.

## 구성 리소스

| 리소스 | 내용 |
| --- | --- |
| VPC | `10.0.0.0/16`, DNS hostname/support 활성화 |
| Public Subnet | `10.0.1.0/24` (`ap-northeast-2a`), `map_public_ip_on_launch = true` |
| Internet Gateway | 퍼블릭 서브넷 라우트 테이블의 `0.0.0.0/0` 타깃 |
| Security Group | 인바운드 TCP 80은 CloudFront origin-facing prefix list에서만, 아웃바운드 전체 허용 |
| IAM | `AmazonSSMManagedInstanceCore` + `AmazonEC2ContainerRegistryReadOnly` + 로그 쓰기 및 SSM 파라미터(`internal-api-token`, `openrouter-api-key`) 읽기 인라인 정책이 붙은 EC2 역할 + 인스턴스 프로파일 |
| IAM 사용자 | `scrolit-dev-operator`(SSM 접속), `scrolit-dev-poller`(뉴스 큐 소비, 요약 결과 전송, 로컬 로그 전송). 액세스 키는 Terraform 밖에서 발급 |
| EC2 | `t4g.small`, Amazon Linux 2023 최신 AMI(arm64), SSH 키 없음, IMDSv2 필수, 인스턴스 프로파일 연결, 하이버네이션 활성화 |
| SSM Parameter | `/scrolit/dev/instance-id` — 인스턴스 ID(`String`). 인스턴스가 교체되면 값도 따라 바뀐다. `/scrolit/dev/internal-api-token` — 내부 저장 API 공유 토큰(`SecureString`, 값은 Terraform 밖에서 넣음). `/scrolit/dev/openrouter-api-key` — OpenRouter API 키(`SecureString`, 요약 Lambda와 백엔드 임베딩 백필이 함께 읽으며 값은 Terraform 밖에서 넣음). `/scrolit/dev/news-store-mapping-uuid` — 저장 Lambda의 이벤트 소스 매핑 UUID. `/scrolit/dev/frontend-bucket` — 프론트엔드 정적 빌드 S3 버킷 이름. `/scrolit/dev/cloudfront-distribution-id` — CloudFront 배포 ID |
| 루트 볼륨 | gp3 16GiB, 암호화, 종료 시 삭제 |
| 퍼블릭 IP | EIP 없이 자동 할당(`associate_public_ip_address = true`). 아웃바운드 전용 |
| S3 | `scrolit-dev-frontend-<account-id>` — 프론트엔드 SPA 빌드 산출물 저장 버킷(퍼블릭 액세스 차단, SSE-S3, CloudFront OAC 전용 읽기) |
| CloudFront | VPC 오리진(`/api/*`, `/internal/*`, `/actuator/*`, 캐시 없음) + S3 OAC 오리진(기본 경로, `Managed-CachingOptimized`, 확장자 없는 경로 `/index.html` 재작성 Function) + 배포(HTTPS 리다이렉트) |
| ACM | `dev.scroll-it.site` 인증서(`us-east-1`, DNS 검증) |
| Route 53 | `dev.scroll-it.site` A/AAAA Alias → CloudFront. 호스팅 영역은 `bootstrap/` 소관 |
| SQS | `scrolit-dev-news-crawled`(크롤러 → 요약기), `scrolit-dev-news-summarized`(요약기 → 저장), 각 큐의 DLQ `scrolit-dev-news-crawled-dlq`, `scrolit-dev-news-summarized-dlq`, SSE-SQS 암호화 |
| Lambda | `scrolit-dev-crawler` — 크롤러. 컨테이너 이미지(`scrolit/dev/crawler:latest`, x86_64), 메모리 1024MB, 타임아웃 600초, 비동기 재시도 0. `scrolit-dev-news-store` — 요약 결과 저장. zip(Python 3.13, x86_64, Powertools 레이어), 메모리 256MB, 타임아웃 45초, 결과 큐 이벤트 소스 매핑(배치 5, 동시 실행 최대 2, **처음에는 꺼짐**) |
| EventBridge Scheduler | `scrolit-dev-crawler` — `rate(1 hour)`로 크롤러 호출. **기본값은 꺼짐**(`var.crawler_schedule_enabled`) |
| DynamoDB | `scrolit-dev-crawler-seen` — 크롤러가 보내거나 보류한 기사, 그리고 반복 실패·포기한 기사 기록(파티션 키 `article_id`, 온디맨드, TTL 없음). `scrolit-dev-crawler-pending` — 전송에 실패해 다음 실행을 기다리는 메시지(같은 키, 평소에는 비어 있음) |
| IAM | 크롤러 실행 역할 `scrolit-dev-crawler-role`(큐 전송, 기록 테이블 읽기·쓰기, 보류 테이블 쓰기·조회·삭제, 로그), 스케줄러 역할 `scrolit-dev-crawler-scheduler-role`(함수 호출), 저장 Lambda 실행 역할 `scrolit-dev-news-store-role`(결과 큐 소비, 토큰 읽기, 로그). EC2 역할에 토큰 읽기, `bootstrap/`의 인스턴스 전원 역할에 매핑 켜고 끄기, `bootstrap/`의 앱 배포 역할(`scrolit-github-actions-app-deploy`)에 프론트엔드 S3 동기화·CloudFront 무효화·SSM 파라미터 읽기 인라인 정책을 붙인다 |
| SNS | `scrolit-dev-incident-io-alarms` 토픽 + incident.io HTTPS 구독(`var.incident_io_sns_endpoint`). 파이프라인 알람 전체가 쓴다. [알람 전달](#알람-전달-incidentio와-slack) 참고 |
| CloudWatch Logs | `/scrolit/dev/app` 로그 그룹, 보존 기간 14일(`var.app_log_retention_days`). `/aws/lambda/scrolit-dev-crawler` 로그 그룹, 보존 기간 90일(`var.crawler_log_retention_days`). `/aws/lambda/scrolit-dev-news-store` 로그 그룹, 보존 기간 14일(`var.news_store_log_retention_days`). `/scrolit/dev/poller`(`var.poller_log_retention_days`)와 `/scrolit/dev/llm`(`var.llm_log_retention_days`) 로그 그룹, 보존 기간 30일 |
| CloudWatch Dashboard | `scrolit-dev-app-logs` — 컨테이너별 로그 표. 콘솔에서 공유한다. `scrolit-dev-pipeline` — DLQ별 메시지 수와 가장 오래된 메시지 나이, 결과 큐와 메인 큐 각각의 메시지 수·가장 오래된 메시지 나이·처리량 그래프, 저장 Lambda의 저장 결과와 실행 그래프, 실패 로그 표, 요약 런타임 오류 그래프, 로컬 요약기와 모델 서버의 경고 및 오류 로그 표 |
| CloudWatch Alarm | [뉴스 파이프라인 알람별 조건과 대응 방법](../../report/2026-12-19-postmortem/current-alarm-list.md). 수집, 요약, 저장, 큐 적체와 OpenRouter 폴백 자동 전환을 다룬다. 로컬 요약기의 수신 중단과 요약 Lambda의 인증 실패 알람은 아래 [요약 런타임 오류 알람](#요약-런타임-오류-알람)에서 설명한다. DLQ별 알람은 아래 [DLQ 알람](#dlq-알람)에서 설명한다. |

AMI는 SSM 퍼블릭 파라미터
`/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64` 를 조회하므로
인스턴스를 만드는 시점의 최신 AL2023 arm64 이미지가 사용된다.
(`t4g` 계열은 Graviton이라 arm64 AMI여야 한다.)

**새 AMI가 나와도 인스턴스는 교체되지 않는다.** `aws_instance`의
`lifecycle.ignore_changes`에 `ami`가 들어 있어서 plan이 AMI 차이를 무시한다.
`associate_public_ip_address`도 같이 무시하는데, 중지·하이버네이트된 인스턴스는
퍼블릭 IP를 반납해 `false`로 읽히기 때문이다. 둘 다 교체를 유발하는 속성이라
무시하지 않으면 apply할 때마다 루트 볼륨이 날아갈 수 있다. `terraform output
ami_id`는 인스턴스가 실제로 쓰는 AMI를 보여 준다. 새 AMI로 올리려면 루트 볼륨
데이터가 사라진다는 점을 감안하고 직접 교체한다.

```bash
terraform apply -replace=aws_instance.dev_server
```

user data(`user_data.sh`)는 `dnf`로 docker를 설치하고 서비스를 활성화한 뒤
하이버네이션 에이전트를 설정하고, Docker Compose v2 플러그인을 설치하고
`ec2-user`를 `docker` 그룹에 추가한다.

Compose v2는 docker CLI 플러그인이라 `dnf install docker`로는 따라오지 않는다.
AL2023 리포지토리에는 `docker-compose-plugin` 패키지가 없어서(`No match for
argument`) 릴리스 바이너리를 `/usr/local/lib/docker/cli-plugins/`에 받는다.
버전을 고정하려면 스크립트의 `COMPOSE_VERSION`을 `v2.x.y` 태그로 바꾼다.

**user data는 최초 부팅 때만 실행된다.** 이 파일을 고쳐도 이미 떠 있는
인스턴스에는 반영되지 않는다. 기존 인스턴스에 반영하려면 인스턴스를
교체하거나(EBS 볼륨과 인스턴스 위 상태가 사라진다) 리포지토리 루트의
`scripts/install-compose.sh`를 SSM RunCommand로 한 번 실행한다.

## 하이버네이션

인스턴스는 하이버네이션(`hibernation = true`)이 켜진 상태로 뜬다. 메모리 내용을
루트 EBS 볼륨에 저장하고 멈췄다가, 다시 시작하면 프로세스와 메모리 상태가 그대로
복원된다. 중지 중에는 인스턴스 요금이 나가지 않고 EBS 요금만 남는다.

```bash
aws ec2 stop-instances --hibernate --instance-ids "$(terraform output -raw instance_id)"
aws ec2 start-instances --instance-ids "$(terraform output -raw instance_id)"
```

하이버네이션이 아니라 일반 중지가 필요하면 `--hibernate` 없이 `stop-instances`를
쓴다. 하이버네이션으로 멈췄는지는 아래로 확인한다.

```bash
aws ec2 describe-instances --instance-ids "$(terraform output -raw instance_id)" \
  --query 'Reservations[].Instances[].StateReason.Message'
```

**퍼블릭 IP는 유지되지 않지만 신경 쓸 필요는 없다.** 자동 할당 IP는 중지할 때
반납되므로 재시작하면 다른 주소가 붙는다. 하지만 서비스는 CloudFront가 private
IP로 연결하는 `https://dev.scroll-it.site`로 접근하고, 셸은 인스턴스 ID 기준의
SSM으로 접근하므로 어느 쪽도 이 주소를 쓰지 않는다([접속 경로](#접속-경로) 참고).

전제 조건과 제약:

- 인스턴스 타입이 지원해야 한다. `t4g.small`은 지원한다
  (`aws ec2 describe-instance-types --instance-types t4g.small
  --query 'InstanceTypes[].HibernationSupported'`).
- 루트 볼륨이 암호화돼 있어야 하고 RAM 이미지가 들어갈 여유가 있어야 한다.
  현재는 RAM 2GiB에 암호화 gp3 16GiB다. `var.instance_type`을 메모리가 큰
  타입으로 바꾸면 `var.root_volume_size`도 같이 늘려야 한다.
- `user_data.sh`가 `ec2-hibinit-agent`를 설치하고 활성화한다. RAM 이미지를 담을
  swap 파일을 루트 볼륨에 잡아주는 에이전트로, 표준 AL2023 이미지에는 이미
  들어 있어 설치는 대개 no-op이다(minimal 이미지에는 없다). 이 작업은
  **최초 부팅 때만** 일어나므로 이미 떠 있는 인스턴스에 나중에 설치해도
  하이버네이션이 되지 않는다. 인스턴스 교체가 필요하다.
- 하이버네이션은 launch 시점 속성이라 `var.hibernation_enabled`를 바꾸면
  인스턴스가 교체된다(루트 볼륨 데이터가 사라진다). apply 전에 plan으로 확인한다.
- 하이버네이션 상태로 60일이 지나면 AWS가 인스턴스를 종료한다.
- 중지·하이버네이트 중에 `terraform apply`를 돌려도 인스턴스는 교체되지 않는다.
  퍼블릭 IP 반납과 새 AMI 모두 `ignore_changes`로 무시한다.

## 접속 경로

```
사용자 ─HTTPS→ dev.scroll-it.site (Route 53 Alias) → CloudFront 배포
               ├─ /api/*, /internal/*, /actuator/* ─HTTP 80→ VPC 오리진 ENI → 인스턴스 private IP
               └─ 그 외 경로 (CloudFront Function: 확장자 없으면 /index.html) → S3 OAC (프론트엔드 SPA)
```

- 주소는 `terraform output url`(`https://dev.scroll-it.site`)이다.
- CloudFront는 백엔드 경로(`/api/*`, `/internal/*`, `/actuator/*`)를 인스턴스의 private IP로 연결하므로 stop/start나 hibernate/resume
  뒤에도 주소가 그대로다.
- **컨테이너는 인스턴스의 80 포트(`var.origin_http_port`)에서 받아야 한다.**
  TLS는 CloudFront에서 끝나고 인스턴스까지는 VPC 안에서 HTTP로 간다.
- 보안그룹은 CloudFront origin-facing prefix list에서 오는 80만 허용한다.
  퍼블릭 IP로 직접 접근할 수 없다.
- 백엔드 경로는 캐시를 끈다(`Managed-CachingDisabled`). 헤더·쿠키·쿼리는 Host를 뺀 전부를 넘긴다
  (`Managed-AllViewerExceptHostHeader`). 오리진 응답 타임아웃은 기본 30초다.
- 프론트엔드 정적 파일은 `scrolit-dev-frontend-<account-id>` S3 버킷에서 OAC로 서빙하며 `Managed-CachingOptimized`를 쓴다.
  SPA 딥링크(`/feed/:id`, `/library` 등) 새로고침은 기본 동작에 연결된 CloudFront Function(`scrolit-dev-frontend-spa-rewrite`)이
  확장자 없는 URI만 `/index.html`로 재작성해 처리한다. 배포 전체에 적용되는 `custom_error_response`는 백엔드 403/404 응답을
  덮어쓰므로 쓰지 않는다.
- 인스턴스가 중지·하이버네이트된 동안에는 백엔드 경로가 5xx를 돌려주며, 프론트엔드 정적 자산은 S3에서 계속 서빙된다.
- 인스턴스가 교체되면(`-replace` 등) VPC 오리진이 새 인스턴스를 가리키도록 갱신되는데,
  배포에 최대 15분 정도 걸린다.
- 프론트엔드 자동 배포(`.github/workflows/deploy-frontend.yml`)는 `main` 푸시 시 `frontend-prototype/`을 빌드해
  해시 자산(`assets/*`)은 장기 캐시, 루트 진입점(`index.html`, `sw.js`, `manifest.webmanifest` 등)은 `no-cache`로 S3에 동기화한 뒤
  CloudFront `/*` 무효화를 실행한다.

**처음 apply하기 전에 `scroll-it.site`가 Route 53으로 위임돼 있어야 한다.**
ACM 인증서를 이 영역의 DNS 레코드로 검증하기 때문이다. 위임 전에 apply하면
`aws_acm_certificate_validation`이 타임아웃까지 기다리다 실패한다. 위임 절차는
[bootstrap/README.md](../bootstrap/README.md#route-53-호스팅-영역)를 참고한다.

## 컨테이너 이미지

이미지 리포지토리 `scrolit/dev` 자체는 이 구성이 아니라 `bootstrap/` 에 있다.
생성 설정과 push 방법은 [bootstrap/README.md](../bootstrap/README.md)를 참고한다.

dev 서버 인스턴스 역할에는 `AmazonEC2ContainerRegistryReadOnly`가 연결돼 있어
인스턴스에서 바로 pull할 수 있다. SSM으로 접속한 뒤 로그인 후 pull한다.

```bash
aws ecr get-login-password --region ap-northeast-2 \
  | docker login --username AWS --password-stdin <account-id>.dkr.ecr.ap-northeast-2.amazonaws.com
docker pull <account-id>.dkr.ecr.ap-northeast-2.amazonaws.com/scrolit/dev:latest
```

이 관리형 정책은 계정 내 **모든** ECR 리포지토리에 대한 읽기 권한을 준다.
`scrolit/dev`로만 제한하려면 인라인 정책으로 바꿔야 한다
(`ecr:GetAuthorizationToken`은 리소스 제한이 불가능해 `"*"`로 둬야 한다).

## 뉴스 큐

크롤러가 기사 1건마다 메시지를 보내고 요약기가 받아 가는 큐, 요약기가 결과를
보내는 큐, 그리고 두 큐의 DLQ다(`sqs.tf`). 메시지 형식은 [summary-pipeline/common/README.md](../../summary-pipeline/common/README.md)에
있다.

| 큐 | 들어가는 메시지 |
| --- | --- |
| `scrolit-dev-news-crawled` | 크롤러가 보내는 일반 기사 |
| `scrolit-dev-news-summarized` | 요약기가 보내는 요약 결과. 저장 Lambda가 받는다 |
| `scrolit-dev-news-crawled-dlq` (원문 DLQ) | 요약에 3번 실패한 기사(SQS가 옮김), 8만 자를 넘어 잘린 기사(크롤러가 직접 보냄) |
| `scrolit-dev-news-summarized-dlq` (결과 DLQ) | 저장에 3번 실패한 요약 결과(SQS가 옮김) |

DLQ를 나눈 이유는 다음에 할 일이 다르기 때문이다. 원문 DLQ의 기사는 요약부터 다시 할지, 결과 DLQ의
메시지는 이미 만든 요약이 어디까지 저장됐는지 확인한다(GitHub 이슈 #35). 분리하기 전에는 결과도
`news-crawled-dlq`로 갔으므로, [남은 메시지를 정리할 때까지](#분리-전-메시지-정리) 원문 DLQ에 요약 결과가 섞여 있을 수 있다.

| 설정 | 메인 큐 | 결과 큐 | DLQ(각각) |
| --- | --- | --- | --- |
| 보존 기간 | 14일(최대) | 14일(최대) | 14일(최대) |
| long polling | 20초(`receive_wait_time_seconds`) | 20초 | - |
| visibility timeout | 30분. 요약 1건 처리 시간보다 길어야 같은 기사가 두 번 요약되지 않는다 | 5분. 받는 Lambda를 만들 때 함수 timeout 이상으로 다시 정한다 | - |
| DLQ로 옮기는 기준 | 3번 받고도 삭제되지 않으면(`maxReceiveCount = 3`) | 같음 | - |

SQS 표준 큐는 메시지가 처음 들어온 시각으로 만료를 계산하고, DLQ로 옮겨도 그 시각을 바꾸지
않는다. 그래서 DLQ에 남는 시간은 14일에서 메인 큐에서 기다린 시간을 뺀 만큼이다. 예를 들어
요약기가 10일 꺼져 있다가 켜진 뒤 3번 실패한 메시지는 DLQ에서 4일 뒤 지워진다. 메인 큐에서
14일을 다 채운 메시지는 DLQ로 가지 않고 그대로 지워진다. DLQ 보존 기간도 이미 최대(14일)라 더
늘릴 수 없다.

두 DLQ는 redrive allow policy로 각자의 원본 큐만 받게 막아 두었다. 이 정책은
`SendMessage`를 막지 않으므로 크롤러가 길이 초과 기사를 원문 DLQ로 직접 보낼 수 있다.

### DLQ 알람

| 알람 | 등급 | 조건 |
| --- | --- | --- |
| `scrolit-dev-news-crawled-dlq-not-empty` | 확인 필요 | 원문 DLQ 대기 메시지 1건 이상 |
| `scrolit-dev-news-summarized-dlq-not-empty` | 확인 필요 | 결과 DLQ 대기 메시지 1건 이상 |
| `scrolit-dev-news-crawled-dlq-surge` | 확인 필요 | 원문 DLQ가 3시간 동안 5건 이상 늘어남 |
| `scrolit-dev-news-summarized-dlq-surge` | 확인 필요 | 결과 DLQ가 3시간 동안 5건 이상 늘어남 |
| `scrolit-dev-news-crawled-dlq-expiring` | 확인 필요 | 원문 DLQ가 7일 동안 한 번도 비지 않음 |
| `scrolit-dev-news-summarized-dlq-expiring` | 확인 필요 | 결과 DLQ가 7일 동안 한 번도 비지 않음 |

두 대기 알람(`-not-empty`)은 서로 영향을 주지 않는다. 한쪽이 `ALARM`이어도 다른 쪽에 첫 메시지가 오면 따로 알린다.

**대기 알람이 이미 ALARM이면 메시지가 더 쌓여도 알림이 오지 않는다.** 그래서 급증 알람을 따로 둔다. 대기 알람마다 자기 DLQ의
`ApproximateNumberOfMessagesVisible`을 5분 단위 `Maximum`으로 보다가 1 이상이면
`ALARM`, 비면 `OK`로 바뀌고, 바뀔 때마다 SNS 토픽을 거쳐 incident.io로
알린다. 같은 상태가 이어지는 동안에는 다시 보내지 않는다. 큐가 오래
비어 있으면 SQS가 지표를 보내지 않으므로 지표가 없는 구간은 정상으로
본다(`treat_missing_data = "notBreaching"`).

알림 본문과 ARN에는 계정 ID가 그대로 들어 있다. 캡처를 공유할 때는 가린다.

### DLQ에 메시지가 왔을 때

알림에는 메시지 수만 있고 어떤 기사인지는 없다. 관리자 자격증명으로 메시지를 꺼내 본다. 꺼낸 메시지는
visibility timeout 동안 숨겨질 뿐 삭제되지 않는다.

```bash
# 결과 DLQ는 news_summarized_dlq_url로 바꾼다
aws sqs receive-message --region ap-northeast-2 \
  --queue-url "$(terraform output -raw news_dlq_url)" --max-number-of-messages 10 \
  --message-system-attribute-names DeadLetterQueueSourceArn SentTimestamp
```

SQS가 옮긴 메시지에는 원래 큐의 ARN이 시스템 속성 `DeadLetterQueueSourceArn`으로 붙는다. 만료 시각은
`SentTimestamp`(처음 큐에 들어온 시각)에서 14일 뒤다.

| DLQ | 단서 | 확인할 것 | 다음 조치 |
| --- | --- | --- | --- |
| 원문 | 원본 큐 속성이 없고 `content.truncated`가 `true` | `original_char_count`와 추출된 본문. 8만 자 뒤의 원문은 메시지에 없다 | 크롤러의 본문 추출을 고친 뒤 다시 수집한다. 되돌리면 잘린 본문으로 요약된다 |
| 원문 | 원본 큐가 `news-crawled` | 요약기와 요약 Lambda 로그에서 스키마 오류, 모델 입력 한도 초과, 생성·검증 API 오류. 결과가 이미 전송되고 원문 삭제만 실패했는지도 본다 | 형식과 길이 문제는 되돌려도 다시 실패한다. 인증이나 장애가 원인이면 고친 뒤 [`redrive-dlq.sh`](../../summary-pipeline/poller/README.md#dlq의-기사를-메인-큐로-되돌리기)로 되돌린다 |
| 결과 | 원본 큐가 `news-summarized` | 저장 Lambda 실패 로그의 `Reason`과 상태 코드, DB의 카드, S3 아카이브. DB 저장은 끝나고 S3 쓰기만 실패했을 수 있다 | 원인을 고친 뒤 **결과 큐로** 되돌린다. 같은 `article_id`는 다시 저장되지 않고 빠진 S3 객체만 채워진다. 요약을 다시 하지 않는다 |

결과 DLQ에는 요약 결과만 들어오므로 원인을 고친 뒤 SQS 기본 redrive로 원본 큐에 되돌릴 수 있다.
원문 DLQ에는 크롤러가 직접 보낸 기사도 섞이므로 통째로 되돌리지 않는다.

```bash
aws sqs start-message-move-task --region ap-northeast-2 \
  --source-arn "$(terraform output -raw news_summarized_dlq_arn)"
```

### 큐 나이 알람과 대시보드

**결과 큐는 DLQ 알람으로 지켜지지 않는다.** DLQ로 옮겨지려면 누군가 받았다가
지우지 못해야 하는데, 받는 쪽이 없는 메시지는 보존 기간(14일)이 지나면 그대로
지워진다. 그래서 `ApproximateAgeOfOldestMessage`가 1일 이상이면 DLQ 알람과 같은
SNS 토픽으로 알린다.

**메인 큐도 같은 방식으로 지킨다.** 요약기는 AWS 밖에서 돌아 메트릭을 보내지 않고,
vLLM이 죽어 있으면 메시지를 받지 않는다. 그래서 요약기 호스트가 꺼지거나 vLLM이
죽거나 액세스 키가 막혀도 기사는 DLQ로 가지 않고 메인 큐에 쌓이기만 한다. 크롤러가
1시간마다 보내므로 가장 오래된 메시지가 1일을 넘으면 그동안 요약기가 받지 않았다는
뜻이고, `scrolit-dev-news-crawled-old-messages` 알람이 같은 토픽으로 알린다.
요약기가 로컬 GPU 호스트에서 늘 켜져 있지는 않으므로 기준을 몇 시간이 아니라 1일로
잡았다. 요약기를 하루 넘게 일부러 끄면 이 알람이 울린다.

**DLQ의 추이는 `pipeline_dashboard.tf`의 `scrolit-dev-pipeline` 대시보드에서 본다.**
알림은 상태가 바뀔 때만 오므로, 메시지가 계속 쌓이는지, 확인하지 않은 메시지가
얼마나 묵었는지는 알림만으로 알 수 없다. 메인 큐와 결과 큐의 나이 알람도 마찬가지라 같은
대시보드에 둔다. 첫 행은 폭 1/4(24칸 중 6칸)짜리 네 개로, 왼쪽부터 원문 DLQ의 메시지 수와 나이, 결과 DLQ의 메시지 수와 나이다.
나머지는 폭 1/3짜리 그래프 열다섯 개와 폭 전체를 쓰는 로그 표 세 개다.
두 번째 행은 결과 큐(`news-summarized`), 세 번째 행은 메인 큐(`news-crawled`)이고 모두 SQS 기본 지표를 쓴다.
요약기는 AWS 밖에서 돌아 자기 메트릭이 없으므로 두 큐의 그래프로 본다.
네 번째부터 여섯 번째 행은 저장 Lambda이고, 아래 "요약 결과 저장 Lambda"의 "메트릭과 알람"에서 설명한다.
일곱 번째 행은 [요약 런타임 오류](#요약-런타임-오류-알람)다. 로컬 요약기가 수신을 멈췄는지, 요약 Lambda의 인증 실패와 로컬의 `UNKNOWN`이 몇 건인지 보여 준다.
여덟 번째와 아홉 번째 행은 로컬 요약기와 모델 서버의 경고 및 오류 로그이고, [로컬 요약기와 모델 서버 로그](#로컬-요약기와-모델-서버-로그)에서 설명한다.

| 그래프 | 지표 | 읽는 법 |
| --- | --- | --- |
| DLQ별 메시지 수 | `ApproximateNumberOfMessagesVisible`(대기), `ApproximateNumberOfMessagesNotVisible`(꺼내 보는 중이거나 숨김), 5분 `Maximum` | 대기 수는 DLQ 알람과 같은 지표다. 두 선이 모두 0이어야 큐가 빈 것이다. 선이 끊긴 구간은 큐가 비어 SQS가 지표를 보내지 않은 구간이다 |
| DLQ별 가장 오래된 메시지 나이 | `ApproximateAgeOfOldestMessage`, 5분 `Maximum`을 일 단위로 나눔 | 계속 올라가면 아무도 DLQ를 확인하지 않았다는 뜻이다. SQS가 옮긴 메시지의 나이는 옮긴 시점부터 세지만 삭제는 원래 큐에 처음 들어온 지 14일 뒤라, 선이 14일에 닿기 전에 지워질 수 있다 |
| 결과 큐 메시지 수 | 결과 큐의 `ApproximateNumberOfMessagesVisible`(대기), `ApproximateNumberOfMessagesNotVisible`(저장 중이거나 실패 뒤 300초 visibility timeout 대기), 5분 `Maximum` | 인스턴스가 자는 동안에는 매핑이 꺼져 대기 수가 오르고, 깨운 뒤 줄어드는 것이 정상이다. 깨어 있는데도 대기 수가 계속 늘면 매핑이 꺼져 있거나 저장이 실패하고 있다. 결과 큐 나이 알람이 울리기 전의 모습이다 |
| 결과 큐 가장 오래된 메시지 나이 | 결과 큐의 `ApproximateAgeOfOldestMessage`, 5분 `Maximum`을 시간 단위로 나눔. 결과 큐 나이 알람의 기준선(24시간)을 가로선으로 함께 그림 | 알람이 보는 지표 그대로다. 선이 꾸준히 올라가면 저장 Lambda의 이벤트 소스 매핑이 받지 않고 있다. 기준선은 알람의 `threshold`에서 가져오므로 알람을 고치면 따라 바뀐다 |
| 결과 큐 시간당 전송 수 | 결과 큐의 `NumberOfMessagesSent`, 1시간 `Sum` | 결과 큐에 보내는 쪽은 요약기뿐이라 요약에 성공한 건수와 같다 |
| 메인 큐 메시지 수 | 메인 큐의 `ApproximateNumberOfMessagesVisible`(대기), `ApproximateNumberOfMessagesNotVisible`(처리 중이거나 재시도 대기), 5분 `Maximum` | 대기 수가 계속 늘면 요약기가 받지 않고 있다. 메인 큐 나이 알람이 울리기 전의 모습이다 |
| 메인 큐 가장 오래된 메시지 나이 | 메인 큐의 `ApproximateAgeOfOldestMessage`, 5분 `Maximum`을 시간 단위로 나눔. 메인 큐 나이 알람의 기준선(24시간)을 가로선으로 함께 그림 | 알람이 보는 지표 그대로다. 선이 꾸준히 올라가면 요약기가 받지 않고 있다. 기준선은 알람의 `threshold`에서 가져오므로 알람을 고치면 따라 바뀐다 |
| 메인 큐 시간당 받은 수·지운 수 | 메인 큐의 `NumberOfMessagesReceived`, `NumberOfMessagesDeleted`, 1시간 `Sum` | 받은 수는 재시도까지 센다. 요약기는 결과를 보낸 뒤에만 지우므로 두 선의 차이가 대략 실패한 시도 수다 |

DLQ의 `NumberOfMessagesSent`는 넣지 않았다. 이 지표는 크롤러가 직접 보낸 길이 초과
기사만 세고, SQS가 3번 실패 뒤 옮긴 메시지는 세지 않아 유입량을 실제보다 적게
보여 준다. 어느 단계에서 왔는지 세려면 각 단계 코드에서 직접 세야 한다. 저장기 몫은
저장 Lambda의 `DlqBound` 메트릭으로 센다. 요약기가 메트릭을 보내게 되면 이 대시보드에 행을 더한다.

큐 URL은 `terraform output news_queue_url`,
`news_summarized_queue_url`, `news_dlq_url`(원문 DLQ), `news_summarized_dlq_url`(결과 DLQ)로 확인한다.

### DLQ 분리 적용과 확인

1. **`terraform plan`에서 삭제와 교체가 없는지 본다.** 결과 DLQ와 그 allow policy, 알람이 추가되고
   `news_summarized`의 redrive policy, `news_dlq`의 allow policy와 알람 설명, 대시보드가 바뀐다.
   `aws_sqs_queue.news_dlq`, `aws_sqs_queue.news`, 크롤러는 바뀌지 않아야 한다. 저장 Lambda의
   `MAX_RECEIVE_COUNT`는 새 DLQ의 ARN이 정해지기 전이라 `(known after apply)`로 보일 수 있다. 값은 그대로 3이다.
2. **세 경로를 하나씩 시험한다.** 각 메시지가 맞는 DLQ에 오는지 확인한다.

   | 경로 | 시험 방법 | 도착할 곳 |
   | --- | --- | --- |
   | 길이 초과 | [`send-test-message.sh`](../../summary-pipeline/crawler/README.md#긴-글-테스트)로 8만 자가 넘는 글을 보낸다 | 원문 DLQ |
   | 요약 실패 | 메인 큐에 본문이 `{}`인 메시지를 보낸다. 요약기가 켜져 있으면 곧바로 3번 실패한다 | 원문 DLQ |
   | 저장 실패 | 결과 큐에 본문이 `{}`인 메시지를 보낸다. 매핑이 켜져 있으면 300초 간격으로 3번 실패한다. `news-store-store-failed` 알람도 함께 울릴 수 있다 | 결과 DLQ |

3. **알람 전이를 본다.** 0건에서 1건이 되면 `ALARM` 알림이 오고, 2건이 되어도 다시 오지 않으며, 비우면 `OK` 알림이 오고,
   다시 1건이 되면 또 와야 한다. 원문 DLQ는 아래 정리를 마쳐야 0건에서 시작할 수 있다. 시험 메시지는 큐를
   purge하지 말고 receipt handle로 하나씩 지운다.

### 분리 전 메시지 정리

**정리가 끝날 때까지 원문 DLQ 알람은 `ALARM`에 머물러, 요약이 새로 실패해도 알림이 오지 않는다.** 그동안에는
대시보드의 원문 DLQ 메시지 수를 직접 확인한다. 결과 DLQ는 새 큐라 처음부터 정상으로 알린다.

1. **원문은 [`redrive-dlq.sh`](../../summary-pipeline/poller/README.md#dlq의-기사를-메인-큐로-되돌리기)로 메인 큐에 되돌린다.**
   메인 큐가 비었을 때 기본 3건씩 옮기고, 옮긴 기사가 3건 돌아오면 스스로 멈춘다.
2. **스크립트가 건너뛴 메시지는 사람이 판단한다.** 잘린 기사와 요약 결과이며 상태 디렉터리의 `skipped.tsv`에 남는다.
   `DeadLetterQueueSourceArn`이 `news-summarized`면 요약 결과다. DB와 S3를 대조해 저장되지 않았으면 결과 큐로 보낸 뒤
   원문 DLQ에서 지운다. 이 큐의 결과를 SQS 기본 redrive로 옮기지 않는다.
3. **되돌릴 원문이 없으면 재처리 cron을 끝낸다.**
4. **11시간 넘게 기다린 뒤 대기, 처리 중, 지연이 모두 0인지 확인한다.** 스크립트는 건너뛴 메시지를 최대 11시간 숨기므로
   대기 수가 0이어도 메시지가 남아 있을 수 있다. 되돌린 기사가 저장됐는지는 `moved.tsv`의 `article_id`로 확인한다.

```bash
aws sqs get-queue-attributes --region ap-northeast-2 \
  --queue-url "$(terraform output -raw news_dlq_url)" \
  --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible ApproximateNumberOfMessagesDelayed
```

### 큐 권한

| 주체 | 실행 위치 | 자격증명 | 권한 |
| --- | --- | --- | --- |
| 크롤러 | Lambda `scrolit-dev-crawler` | 실행 역할 `scrolit-dev-crawler-role`(`crawler.tf`) | 메인 큐와 원문 DLQ에 `SendMessage`. 큐 URL은 환경 변수로 받으므로 `GetQueueUrl`은 없다 |
| 요약기(poller) | AWS 밖(로컬 컨테이너, prod는 온프레미스 VM) | IAM 사용자 `scrolit-dev-poller`의 액세스 키(`iam_poller_user.tf`) | 메인 큐에 `ReceiveMessage`, `DeleteMessage`, `ChangeMessageVisibility`, `GetQueueAttributes`, `GetQueueUrl`. 결과 큐에 `SendMessage`, `GetQueueUrl`. 로그 그룹 `/scrolit/dev/poller`와 `/scrolit/dev/llm`에 `logs:CreateLogStream`, `logs:PutLogEvents` |
| 요약 결과 저장 | Lambda `scrolit-dev-news-store`(이벤트 소스 매핑) | 실행 역할 `scrolit-dev-news-store-role`(`news_store.tf`) | 결과 큐에 `ReceiveMessage`, `DeleteMessage`, `GetQueueAttributes`. 매핑이 함수 역할로 큐를 읽는다 |

- 크롤러는 길이 초과 기사를 원문 DLQ로 직접 보내므로 그 큐에도 `SendMessage`가 필요하다.
  요약기는 DLQ 권한이 없다. 메시지는 redrive policy가 옮기므로 소비자 권한이 필요 없다.
- 처음에는 크롤러를 이 인스턴스 위 컨테이너로 돌릴 계획이라 인스턴스 역할에 큐 전송
  권한을 두었다. 크롤러를 Lambda로 옮기면서 지웠다. 인스턴스 역할 권한은 인스턴스 위
  **모든** 컨테이너(백엔드 포함)가 받으므로 쓰지 않는 권한을 남기지 않는다.

poller 키는 operator 키와 같은 스크립트로 발급한다([액세스 키 발급](#액세스-키-발급)).

## 크롤러 Lambda

크롤러([summary-pipeline/crawler](../../summary-pipeline/crawler/LAMBDA.md))는 컨테이너
이미지 Lambda `scrolit-dev-crawler`로 돈다(`crawler.tf`). EventBridge Scheduler가
주기적으로 호출하면 피드를 읽고, 새 기사를 메인 큐(8만 자를 넘어 잘린 기사는 원문 DLQ)로
보낸 뒤, 보낸 기사를 DynamoDB 테이블 `scrolit-dev-crawler-seen`에 기록한다. 다음
실행은 기록된 기사를 건너뛴다.

**보내지 못한 메시지는 보류했다가 다음 실행이 먼저 보낸다.** 전송이 실패하면 메시지
전체를 `scrolit-dev-crawler-pending`에 넣고, 같은 트랜잭션으로 기록 테이블에도 적는다.
크롤러는 피드마다 최신 10건만 보기 때문에, 이렇게 하지 않으면 새 글에 밀려 범위를
벗어난 기사는 다시 보낼 길이 없다. 다음 실행은 피드를 읽기 전에 보류 메시지를 오래된
것부터 보내고, 보낸 것은 보류 테이블에서 지운다.

- 한 실행에서 전송이 한 번 실패하면, 그 실행의 나머지 메시지는 SQS를 부르지 않고 바로
  보류한다. 메시지마다 boto3 재시도(최대 5번)를 기다리면 타임아웃을 넘길 수 있다.
  수집은 멈추지 않는다.
- 보류 메시지는 자동으로 버리지 않는다. 보낼 수 있을 때까지 매 실행이 다시 시도한다.
- 보류 메시지가 남은 실행은 에러(`MessagesHeld`)로 끝나고, 알람
  `scrolit-dev-crawler-errors`가 울린다. DynamoDB 오류,
  타임아웃 같은 다른 실패도 같은 알람이 잡는다. 알람은 1시간 단위로 보므로 알림이 최대
  1시간 늦을 수 있고, 에러 없이 1시간이 지나면 `OK`로 돌아온다.

```bash
# 보류 중인 메시지 수
aws dynamodb scan --region ap-northeast-2 --select COUNT \
  --table-name "$(terraform output -raw crawler_pending_table_name)"
```

**피드 상태 알람.** 크롤러는 1시간마다 돌므로, 아래 알람은 "최근 N시간의 모든 실행에서" 문제가 있었다는 뜻이다. 가끔 한 번 실패하는 사이트로는 울리지 않는다. 메트릭에 사이트 차원이 없어(피드마다 커스텀 메트릭이 하나씩 늘어난다) 알람은 문제가 있다는 것만 알리고, 어느 사이트인지는 알람 설명에 적힌 Logs Insights 조건으로 크롤러 로그에서 찾는다. 모두 `crawler.tf`의 `local.crawler_health_alarms`에 있고, 실행이 없는 시간은 정상으로 본다.

| 알람 | 메트릭 | 울리는 조건 | 사이트를 찾는 로그 |
| --- | --- | --- | --- |
| `scrolit-dev-crawler-fetch-blocked` | `FetchBlocked` 1시간 합계 | 3시간 연속 1 이상 | `page blocked`, `feed fetch failed: HTTP 401/403/429/451` |
| `scrolit-dev-crawler-feed-errors` | `FeedErrors` 1시간 합계 | 6시간 연속 1 이상 | `feed fetch failed`, `feed has no entries` |
| `scrolit-dev-crawler-feeds-stale` | `FeedsStale` 1시간 최댓값 | 3시간 연속 1 이상 | `newest entry is N days old` |

- 알림은 상태가 바뀔 때만 온다. 한 사이트 때문에 ALARM에 머무는 동안 다른 사이트가 같은 문제를 일으켜도 다시 알리지 않으니, 원인 사이트를 `feeds.csv`에서 빼거나 고쳐 OK로 돌려 둔다.
- `FeedErrors`와 `FeedsStale`는 이 메트릭을 출력하는 크롤러가 배포된 뒤부터 값이 생긴다. 그 전에는 데이터가 없어 OK로 남는다.

**처음 apply하기 전에 `scrolit/dev/crawler:latest` 이미지를 push해야 한다.** 함수는
이미 있는 이미지로만 만들 수 있다. push 방법은 [bootstrap/README.md](../bootstrap/README.md#크롤러-리포지토리)에 있다.
이후 이미지를 바꿔도 Terraform은 함수의 이미지를 되돌리지 않는다(`image_uri`는
`ignore_changes`).

**배포 순서: push → 함수 갱신 → `deployed` 태그 옮기기.** 마지막 단계를 빠뜨리지 않는다.
함수가 쓰는 이미지가 태그 없는 이미지로 남으면 라이프사이클 정책이 언젠가 지우고, 그러면
함수가 `Failed`가 된다(bootstrap/README.md의 "크롤러 리포지토리"). 처음 apply한 뒤에도 2~3단계를
한 번 한다. 태그는 Lambda가 실제로 쥐고 있는 digest(`ResolvedImageUri`)에 붙인다.

```bash
FN="$(terraform output -raw crawler_function_name)"
REPO_URL="$(terraform -chdir=../bootstrap output -raw crawler_ecr_repository_url)"

# 1. 새 이미지를 latest로 push (bootstrap/README.md의 "크롤러 리포지토리")

# 2. 함수를 새 latest로 갱신하고 끝날 때까지 기다린다
aws lambda update-function-code --region ap-northeast-2 --function-name "$FN" --image-uri "$REPO_URL:latest" --architectures x86_64
aws lambda wait function-updated --region ap-northeast-2 --function-name "$FN"

# 3. 함수가 쓰는 이미지에 deployed 태그를 옮긴다
DIGEST="$(aws lambda get-function --region ap-northeast-2 --function-name "$FN" \
  --query 'Code.ResolvedImageUri' --output text | cut -d@ -f2)"
IMAGE=(--region ap-northeast-2 --repository-name scrolit/dev/crawler --image-ids imageDigest="$DIGEST")
# 매니페스트는 여러 줄 JSON이라 미디어 타입과 따로 받는다
MANIFEST="$(aws ecr batch-get-image "${IMAGE[@]}" --query 'images[0].imageManifest' --output text)"
MEDIA_TYPE="$(aws ecr batch-get-image "${IMAGE[@]}" --query 'images[0].imageManifestMediaType' --output text)"
aws ecr put-image --region ap-northeast-2 --repository-name scrolit/dev/crawler --image-tag deployed \
  --image-manifest "$MANIFEST" --image-manifest-media-type "$MEDIA_TYPE"
```

아키텍처를 전환할 때는 새 아키텍처로 이미지를 빌드한 뒤 위 `update-function-code`에서 이미지와 아키텍처를 함께 갱신한다. 이후 Terraform 계획을 확인해 상태를 반영한다. `image_uri`는 변경을 무시하므로 아키텍처 설정만 바꾸고 apply하지 않는다.

`deployed`가 이미 그 이미지에 붙어 있으면 `put-image`가 `ImageAlreadyExistsException`을
내는데, 할 일이 없다는 뜻이므로 무시한다.

| 설정 | 값 | 이유 |
| --- | --- | --- |
| 실행 주기 | `rate(1 hour)` (`var.crawler_schedule_expression`) | |
| 피드당 확인 건수 | 10 (`var.crawler_max_per_feed`, 함수 환경 변수 `MAX_PER_FEED`) | 가장 많이 올라오는 피드가 1시간에 약 8건(2026-10-29 측정). 이미 보낸 글은 DynamoDB 조회 1번으로 건너뛰어 페이지를 다시 받지 않는다 |
| 기사별 최대 실패 횟수 | 3 (`var.crawler_max_fail_attempts`, 함수 환경 변수 `MAX_FAIL_ATTEMPTS`) | `teaser_only`·`too_short`로 3회 실패하면 `seen` 테이블에 포기 상태로 기록하고 이후 건너뛴다. `fetch-blocked` 알람(3시간 연속)과 맞춘다 |
| 메모리 | 1024MB (`var.crawler_memory_mb`) | Lambda는 메모리에 비례해 CPU를 준다. 본문 추출이 CPU를 쓴다 |
| 타임아웃 | 600초 (`var.crawler_timeout_seconds`) | 60개 피드 한 번에 약 20초. 기록이 빈 첫 실행은 기사 페이지를 더 많이 받는다 |
| 재시도 | 스케줄러 0번, Lambda 비동기 호출 0번 | 실패 직후 다시 해도 결과가 같을 가능성이 높고, 보내지 못한 메시지는 보류 테이블에 남아 다음 실행이 보낸다 |
| 동시 실행 제한 | 두지 않음 | 실행 시간(1분 미만)이 주기(1시간)보다 훨씬 짧아 겹치지 않는다 |

수집량 대시보드는 `crawler_dashboard.tf`의 `scrolit-dev-crawler`다. EMF 커스텀 메트릭(`ScrolIT/Crawler`, 차원 `FunctionName`)으로 그래프 7개를 한 줄에 세 개씩 배치한다(`local.crawler_metric_graphs`). 순서는 수집·메인 큐 전송·중복 제외·새 보류 건수의 시간별 합계, 거부된 요청(피드와 기사 페이지, HTTP 401·403·429·451) 수의 시간별 합계, 쓰지 못한 피드(받지 못했거나 항목이 없음, 원인 무관) 수의 시간별 합계, 수집량의 일별 합계다. 피드 자체가 403이면 두 그래프에 모두 잡힌다. 그 아래는 Logs Insights 표 두 개다. 하나는 실행마다 남는 집계 한 줄(`feeds=60 {...}`)만 최근 200개, 다른 하나는 집계 줄·보낸 기사 링크(INFO)와 모든 WARNING·ERROR, 타임아웃을 레벨 열과 함께 최근 500줄 보여 준다. 성공 로그는 INFO로 두고 쿼리에서 내용으로 골라낸다. 메트릭을 출력하는 새 크롤러 이미지 배포와 Terraform 적용이 필요하며, 기존 배포에 자동 반영되지 않는다. 계산 기준과 확인 방법은 [LAMBDA.md](../../summary-pipeline/crawler/LAMBDA.md#수집량-메트릭-배포-대기)를 참고한다.

**스케줄은 기본값이 꺼져 있다(`var.crawler_schedule_enabled = false`).** 메인 큐는
메시지를 14일(최대) 보관하고, 크롤러는 한 번 보낸 기사를 다시 보내지 않는다. 요약기가 돌지
않는 동안 쌓인 기사는 14일이 지나면 DLQ로도 가지 않고 사라진다. 보존 기간은 원래 4일이었는데,
요약기가 며칠 꺼져 있어도 기사를 잃지 않도록 2026-10-30에 최대로 늘렸다. 켜기 전에는 직접 호출해 확인한다.

```bash
aws lambda invoke --region ap-northeast-2 --invocation-type RequestResponse \
  --function-name "$(terraform output -raw crawler_function_name)" /dev/stdout
```

반환값과 로그(`/aws/lambda/scrolit-dev-crawler`)의 마지막 줄에 집계가 나온다. 집계 키는
[LAMBDA.md](../../summary-pipeline/crawler/LAMBDA.md)에 있다.

## 요약 결과 저장 Lambda

`news_store.tf`의 `scrolit-dev-news-store`가 결과 큐(`scrolit-dev-news-summarized`)를 이벤트 소스 매핑으로 읽어,
메시지마다 백엔드 내부 API(`POST https://dev.scroll-it.site/internal/news`)를 한 번씩 호출한다.
백엔드가 `news_card`와 `news_source_link`에 저장한다. API와 메시지 → DB 대응은 GitHub 이슈 #21에 있다.
코드는 [`summary-pipeline/storer`](../../summary-pipeline/storer/README.md)에 있다.

| 항목 | 값 | 이유 |
| --- | --- | --- |
| 배포 | 함수 생성 시 Terraform의 `archive_file`이 초기 ZIP을 제공한다. 이후 GitHub Actions가 `handler.py` 한 파일을 ZIP으로 묶어 함수 코드를 갱신한다 | Powertools는 AWS가 공개한 레이어(`var.powertools_layer_arn`), boto3는 런타임에서 받는다 |
| 경로 | CloudFront 경유, VPC 밖 | 다른 요청과 같은 길이라 보안 그룹과 네트워크 설정을 바꾸지 않는다. 대신 경로가 인터넷에 열리므로 공유 토큰으로 인증한다 |
| 실패 처리 | 실패한 메시지만 보고(`ReportBatchItemFailures`) | 3번 실패하면 SQS가 결과 DLQ로 옮기고 결과 DLQ 알람이 울린다. 모두 실패해도 예외를 내지 않고 전부 실패로 보고한다 |
| 배치·동시 실행 | 배치 5, 동시 실행 최대 2 | 요청마다 8초 제한이라 5건이 함수 타임아웃(45초) 안에 끝난다. 작은 인스턴스에 요청이 몰리지 않게 한다 |
| visibility timeout | 결과 큐 300초 | AWS 권장값인 함수 타임아웃의 6배(270초) 이상 |

**매핑은 꺼진 채 만들어지고, Terraform은 이후 켜짐 상태를 무시한다**(`ignore_changes = [enabled]`).
저장 API가 dev 서버에 배포되기 전에 켜면 쌓여 있던 결과가 모두 세 번 실패해 결과 DLQ로 옮겨진다.
켜고 끄는 것은 사람과 워크플로가 맡는다. 꺼진 동안 결과는 큐에서 최대 14일 기다리고,
1일이 넘으면 `scrolit-dev-news-summarized-old-messages` 알람이 울린다.

### 코드 배포

[저장 Lambda 배포 워크플로](../../.github/workflows/deploy-news-store.yml)는 `main`에 저장기 경로나 워크플로 파일 변경이 들어오면
`pytest`를 실행한 뒤 기존 함수에 ZIP을 올린다. 갱신이 끝나면 함수 상태와 ZIP의 SHA-256 해시를 확인한다.
`main`에서 수동 실행할 수도 있다. 첫 실행 전에 [bootstrap의 앱 배포 역할](../bootstrap/README.md#앱-배포-역할-scrolit-github-actions-app-deploy)에 저장 Lambda 권한을 apply한다.

Terraform은 함수 설정을 계속 관리한다. 함수 생성 이후에는 `ignore_changes = [filename, source_code_hash]`를 적용해 워크플로가 올린 코드를 유지한다.
첫 자동 배포가 성공하면 이 구성의 `terraform plan`에서 배포된 함수 코드가 유지되는지 확인한다.

### 메트릭과 알람

함수는 호출마다 EMF로 커스텀 메트릭(`ScrolIT/NewsStore`, 차원 `FunctionName`)을 남기고, 실패한 메시지마다 WARNING 로그를 남긴다.
메트릭 정의는 [storer README의 "메트릭과 로그"](../../summary-pipeline/storer/README.md#메트릭과-로그)에 있다.
매핑에는 `metrics_config { metrics = ["EventCount"] }`를 켜서 매핑 자체의 메트릭(`AWS/Lambda`, 차원 `EventSourceMappingUUID`)도 받는다.
Lambda `Errors`는 쓰지 않는다. 실패한 메시지를 예외 대신 보고하므로(`raise_on_entire_batch_failure=False`) 저장이 모두 실패해도 0이다.

`scrolit-dev-pipeline` 대시보드의 4행은 저장 결과, 5행은 함수와 매핑의 실행이다. 그래프는 모두 1시간 단위다.
6행은 폭 전체를 쓰는 실패 로그 표다.

| 그래프 | 지표 | 읽는 법 |
| --- | --- | --- |
| 시간당 저장 결과 | `Stored`, `StoreFailed`(합계), `DlqBound`, `Sum` | 호출마다 0도 보내므로 0인 선은 "돌았지만 저장할 것이 없었다", 끊긴 구간은 "돌지 않았다"(매핑이 꺼짐)이다. 이미 저장된 기사(200)는 세지 않는다 |
| 원인별 저장 실패 | `StoreFailed`, 차원 `Reason`(`4xx`, `5xx`, `network`, `other`), `Sum`, 누적 | `4xx`는 대개 토큰(401, 403), `5xx`는 백엔드, `network`는 인스턴스가 꺼졌거나 CloudFront 문제다. 실패가 있을 때만 값이 있다 |
| 저장까지 걸린 시간 | `EndToEndLatency`의 `p50`, `Maximum`, `SummaryToStoreLatency`의 `p50`을 분 단위로 나눔 | 크롤링부터 저장까지와 요약부터 저장까지다. 두 값의 차이가 요약에 걸린 시간이다. 새로 저장한 기사만 센다 |
| 시간당 호출 수 | `Invocations`, `Sum` | 호출 한 번이 메시지 최대 5건이라 기사 수가 아니다 |
| 배치 처리 시간과 API 응답 시간 | `Duration`의 `Average`, `Maximum`, `ApiLatency`의 `p50`, `p99` | `Duration`은 배치 하나, `ApiLatency`는 내부 API 요청 하나다. 함수 타임아웃은 45초, 요청 타임아웃은 8초다 |
| 매핑이 처리한 메시지 | `PolledEventCount`, `DeletedEventCount`, `FailedInvokeEventCount`, `Sum` | 읽은 수와 지운 수로 매핑이 큐를 제대로 비우는지 본다. `FailedInvokeEventCount`는 함수를 아예 부르지 못한 경우(함수 삭제, 권한 문제)를 잡는 유일한 지표지만, 함수 오류와 부분 실패도 포함하므로 원인별 저장 실패와 함께 본다 |
| 실패 로그 표 | 함수 로그 그룹의 WARNING, ERROR 줄과 타임아웃, 런타임 오류 줄(옛 형식의 `Task timed out`, 새 형식 `REPORT` 줄의 `Status: timeout`, `Status: error`), 최근 500줄 | 위 그래프가 실패 건수를 세면, 이 표는 어떤 기사가 왜 실패했는지 보여 준다. WARNING 한 줄이 실패한 메시지 하나이고, 상태 코드나 네트워크 예외와 받은 횟수가 들어 있다. 타임아웃되거나 런타임이 죽은 호출은 메트릭을 남기지 못하므로 이 표에만 나온다. 성공 로그(INFO)는 하루 수백 줄이라 넣지 않았다. 저장된 기사는 `scrolit-dev-app-logs`의 Spring 표에서 본다 |

`EventCount` 그룹은 `InvokedEventCount`와 `FilteredOutEventCount`도 내보내지만 쓰지 않는다. 필터를 쓰지 않고 throttle도 거의 없어,
앞의 것은 `PolledEventCount`와 거의 같고 뒤의 것은 늘 0이다.

**`scrolit-dev-news-store-store-failed` 알람은 저장 실패가 15분 구간 두 번 연속 있으면 울린다.**
`StoreFailed` 합계의 15분 `Sum`이 1 이상인 구간이 두 번 이어지면 울린다. 실패한 메시지는 300초 뒤 다시 오므로,
재시도에서 성공한 한 번의 실패로는 울리지 않고 실패가 이어질 때 울린다. 끝내 실패한 메시지는 결과 DLQ 알람도 잡는다.
매핑이 꺼져 값이 없는 구간은 실패로 보지 않는다. 어떤 기사가 왜 실패했는지는 대시보드 6행의 실패 로그 표에서 보거나,
대시보드 기간(7일)보다 앞이거나 표의 500줄을 넘으면 함수 로그 그룹에서 Logs Insights로 찾는다.

```
filter ispresent(Reason)
| fields @timestamp, Reason, status, article_id, receive_count
| sort @timestamp desc
```

`FailedInvokeEventCount`가 부분 실패에서 실패한 메시지만 세는지 배치 전체를 세는지는 확인하지 않았다(GitHub 이슈 #37).
두 방식을 구분하려면 2건 이상 담긴 배치에서 일부만 실패해야 하는데, 2026년 12월 29일까지는 배치가 모두 1건이라 어느 방식이든 값이 같았다.
`batch_size = 5`는 최댓값이고, 요약기가 결과를 1건씩 보내며 매핑은 배치가 차기를 기다리지 않아 큐에 메시지가 거의 쌓이지 않기 때문이다.
실패 건수는 `StoreFailed`로 정확히 알 수 있고 `FailedInvokeEventCount`에 걸린 알람도 없어, 일부러 시험하지 않았다.
여러 건이 묶인 배치에서는 `FailedInvokeEventCount`를 실패 건수로 읽지 말고 `StoreFailed`를 본다.

### 처음 켜는 순서

1. `infra/dev` apply. 함수, 매핑(꺼짐), 토큰 파라미터(값은 `unset`)가 생긴다.
2. 토큰 값을 넣는다. 값은 state에 남지 않도록 Terraform 밖에서 쓴다. Terraform은 placeholder를
   write-only 인수 `value_wo`로 넘기므로, 이후 plan이나 apply의 refresh도 토큰을 state로 읽어 오지 않는다
   (`ignore_changes`만으로는 덮어쓰기만 막고 state에 저장되는 것은 막지 못한다).

   ```bash
   ./put-internal-api-token.sh
   ```

   `openssl rand -hex 32`로 만든 값을 `put-parameter`로 쓰고, 토큰은 화면에 출력하지 않는다.
   파라미터에 이미 토큰이 들어 있으면 덮어쓰지 않고 멈춘다. 쓰고 있는 토큰을 바꿀 때는
   `--rotate`를 붙인다. 그러면 백엔드와 함수가 새 값을 읽을 때까지 서로 다른 토큰을 쓴다.

   토큰 파라미터 리소스를 Terraform에서 고치면 프로바이더가 값을 다시 쓴다. `value_wo_version`을 올리면
   placeholder `unset`이 진짜 토큰을 덮어쓰고, 버전을 그대로 둔 채 설명 같은 다른 인수만 바꾸면 빈 값 때문에
   apply가 실패한다. 어느 쪽이든 그 뒤에 `./put-internal-api-token.sh --rotate`를 다시 실행한다.

   함수는 실행 환경마다 한 번 읽어 두고, API가 401을 주면 다음 호출에서 다시 읽는다.
   백엔드도 같은 파라미터를 읽는다(EC2 역할에 읽기 권한이 있다).
3. 백엔드의 저장 API가 dev 서버에 배포되면 직접 확인한다. 헬스 체크는 200, 저장은 201,
   다시 보내면 200, 토큰이 틀리면 401이어야 한다.

   ```bash
   curl -i https://dev.scroll-it.site/api/health/news-store
   TOKEN=$(aws ssm get-parameter --region ap-northeast-2 --name /scrolit/dev/internal-api-token \
     --with-decryption --query Parameter.Value --output text)
   curl -i -X POST https://dev.scroll-it.site/internal/news \
     -H "Content-Type: application/json" -H "X-Internal-Token: $TOKEN" \
     --data @../../summary-pipeline/common/examples/news-summarized.json
   ```

4. 매핑을 켠다. 쌓여 있던 결과가 처리된다. 인스턴스가 자고 있다면 이 단계 대신
   깨우기 워크플로를 실행하면 된다. 헬스 체크가 200이면 워크플로가 매핑을 켠다.

   ```bash
   aws lambda update-event-source-mapping --region ap-northeast-2 \
     --uuid "$(terraform output -raw news_store_mapping_uuid)" --enabled
   ```

### 인스턴스를 재우고 깨울 때

- `hibernate-dev.yml`은 인스턴스를 재우기 **전에** 매핑을 끈다. 자는 동안 API가 응답하지 않으므로
  켜 둔 채로 두면 결과가 결과 DLQ로 넘어간다. 끄기 호출은 `Disabling`을 돌려주고 바로 끝나므로, 매핑이 `Disabled`가
  될 때까지 3초 간격으로 최대 약 2분 기다린 뒤 재운다. 도중에 다시 켜지면 재우지 않고 실패한다.
  2분이 지나도 `Disabling`이거나 상태를 읽을 권한이 없으면 경고만 남기고 재운다.
- `wake-dev.yml`은 인스턴스가 깬 뒤 `https://dev.scroll-it.site/api/health/db`가 200을 줄 때까지
  기다린다(최대 5분). 그다음 저장 API 헬스 체크 `/api/health/news-store`를 한 번 보고, 200일 때만 매핑을 켜고,
  매핑이 `Enabled`가 될 때까지 3초 간격으로 최대 약 2분 기다린다. 켜기 호출은 `Enabling`을 돌려주고 바로 끝나기 때문이다.
  상태를 읽는 권한(`lambda:GetEventSourceMapping`)은 `news_store.tf`가 붙이며, apply 전이라 읽지 못하면 켜기만 요청하고 성공으로 끝낸다.
  이 헬스 체크는 저장 API가 배포되고 백엔드가 SSM에서 `unset`이 아닌 토큰을 읽었을 때만 200을 준다
  (GitHub 이슈 #21). 404(아직 배포 전)나 503(토큰 없음)이면 매핑을 끈 채로 두고 워크플로는 성공으로 끝난다.
  깨울 때 매핑이 켜지지 않게 하려면 백엔드가 이 헬스 체크에 200을 주지 않게 한다.
- 두 워크플로는 `/scrolit/dev/news-store-mapping-uuid`로 매핑을 찾는다. 이 파라미터와 권한은
  `infra/dev` apply로 생기므로, 워크플로 변경을 main에 넣기 **전에** apply해야 재우기 워크플로가 실패하지 않는다.

매핑 상태와 실패한 호출은 이렇게 확인한다.

```bash
aws lambda get-event-source-mapping --region ap-northeast-2 \
  --uuid "$(terraform output -raw news_store_mapping_uuid)" --query State
aws logs tail /aws/lambda/scrolit-dev-news-store --region ap-northeast-2 --since 1h
```

## 요약 분석 아카이브 (S3 + Glue + Athena)

`summary_archive.tf`는 요약·검증 분석 데이터를 S3에 적재하고 Athena로 조회하기 위한 리소스를 만든다(GitHub 이슈 #63).

| 리소스 | 이름 | 용도 |
| --- | --- | --- |
| S3 버킷 | `scrolit-dev-summary-archive-<account-id>` | 기사별 NDJSON(`summarized/v3/dt=YYYY-MM-DD/<article_id>.json`), 기존 DB 백업(`legacy/`), Athena 쿼리 결과(`athena-results/`, 30일 만료). 퍼블릭 차단, SSE-S3, 버전 관리 없음 |
| Glue Data Catalog DB·테이블 | `scrolit_dev_summary_archive.summarized_v3` | 메타스토어 전용(ETL·Crawler 없음). OpenX `JsonSerDe`와 `dt` partition projection(`2026-12-01`~`NOW+1DAY`)으로 별도 파티션 등록 없이 조회 |
| Athena 작업 그룹 | `scrolit-dev-summary-archive` | 결과 위치 `athena-results/` 강제, 쿼리당 스캔 상한 1 GiB |

저장 Lambda(`news_store.tf`) 역할에는 `summarized/*`에 대한 `s3:PutObject` 권한과 `ARCHIVE_BUCKET` 환경 변수가 붙는다.
백엔드 저장 API(`POST /internal/news`)가 2xx와 `{"id": <news_card_id>}`를 돌려준 뒤 S3에 쓰며, S3 쓰기가 실패하면 SQS 재시도로 넘긴다.

## 컨테이너 로그

dev 서버의 컨테이너 로그는 Docker의 `awslogs` 로그 드라이버가 CloudWatch Logs로
보낸다(`logs.tf`). 드라이버 설정은 리포지토리 루트의 `docker-compose.dev.yml`에 있고,
보는 방법은 [scripts/README.md](../../scripts/README.md#컨테이너-로그)에 있다.

| 리소스 | 내용 |
| --- | --- |
| `aws_cloudwatch_log_group.app` | `/scrolit/dev/app`, 보존 기간 `var.app_log_retention_days`(기본 14일) |
| `aws_iam_role_policy.app_logs` | 인스턴스 역할에 이 그룹의 `logs:CreateLogStream`, `logs:PutLogEvents`만 허용 |

- **그룹은 드라이버가 아니라 Terraform이 만든다.** 드라이버가 만든 그룹은 보존 기간이
  무기한이고 `default_tags`가 붙지 않는다. 그래서 역할에 `logs:CreateLogGroup`을 주지 않았고,
  이 구성을 apply하기 전에 `docker-compose.dev.yml`이 배포되면 컨테이너가 뜨지 않는다.
- 그룹 이름은 `docker-compose.dev.yml`의 `awslogs-group`에 문자열로 다시 적혀 있다.
  한쪽만 바꾸면 컨테이너가 뜨지 않는다.
- dockerd는 IMDS에서 인스턴스 역할 자격증명을 받는다. dockerd는 호스트 프로세스이므로
  hop limit이 1이어도 되고, 컨테이너용으로 정한 2(`ec2.tf`)에도 영향을 받지 않는다.
- 다른 계정과 로그를 공유하는 계획(대시보드 공유, OAM)은 [roadmap.md](roadmap.md)에 있다.

### 로컬 요약기와 모델 서버 로그

요약기와 `llama-server`는 AWS 밖의 GPU 호스트에서 돈다. 같은 호스트의 Fluent Bit가 로그 파일을
읽어 보낸다. 전달 방식, 로그 형식, 확인 절차는
[poller README의 "로그"](../../summary-pipeline/poller/README.md#로그)에 있다.

| 리소스 | 내용 |
| --- | --- |
| `aws_cloudwatch_log_group.poller` | `/scrolit/dev/poller`, 보존 기간 `var.poller_log_retention_days`(기본 30일) |
| `aws_cloudwatch_log_group.llm` | `/scrolit/dev/llm`, 보존 기간 `var.llm_log_retention_days`(기본 30일) |
| `aws_iam_user_policy.poller`의 `ShipLogs` | 요약기 사용자에게 두 그룹의 `logs:CreateLogStream`, `logs:PutLogEvents`만 허용 |

- **이 구성을 먼저 apply하고 GPU 호스트에서 compose를 다시 띄운다.** Fluent Bit에는 `logs:CreateLogGroup`이 없어
  그룹이 없으면 보내지 못하고 재시도한다. 요약은 그동안에도 계속된다.
- `logs:DescribeLogStreams`는 주지 않았다. Fluent Bit 5.2.2를 가짜 엔드포인트에 연결해 보니 위 두 API만 호출했다.
- 보존 기간은 DLQ 메시지가 남는 최대 14일보다 길게 잡았다. DLQ에 있는 메시지의 실패 로그를 `message_id`로 찾을 수 있어야 한다.
- 그룹 이름은 `summary-pipeline/fluent-bit/fluent-bit.yaml`에도 적혀 있다. 한쪽만 바꾸면 로그가 오지 않는다.

`scrolit-dev-pipeline` 대시보드의 마지막 두 행에서 최근 500줄을 본다.

| 표 | 내용 |
| --- | --- |
| 로컬 요약기 | `level`이 `WARNING`, `ERROR`, `CRITICAL`인 JSON 로그. `poller_failure` 한 줄이 실패한 수신 한 번이고 `stage`와 `error_code`가 단계와 원인이다. `poller_paused`는 수신을 멈춘 동안 5분마다 나온다 |
| 로컬 모델 서버 | 정보 수준이 아닌 줄. 수준 표시가 없는 `GGML_ASSERT`, CUDA 오류도 나온다. 하루 수백 줄씩 나오는 프롬프트 캐시 정리 경고는 뺐다 |

**표가 비어 있어도 정상이라고 단정하지 않는다.** Fluent Bit나 호스트가 멈춰도 비기 때문이다. 원문 큐의 메시지 나이와
로그 그룹의 마지막 이벤트 시각을 함께 본다.

### 요약 런타임 오류 알람

요약기는 예외를 잡아 재시도하고, 요약 Lambda는 실패한 메시지 ID만 돌려준다. 그래서 Lambda `Errors`로는 실패를 알 수 없다.
`runtime_errors.tf`의 Metric Filter가 JSON 로그의 `event`와 `error_code`를 보고 일치하는 줄을 1로 센다(GitHub 이슈 #87).

로컬 요약기는 키나 크레딧이 거부되거나 서로 다른 메시지 6건이 연달아 실패하면
[수신을 멈추고](../../summary-pipeline/poller/README.md#계속-실패하면-수신을-멈춘다) 5분마다 `poller_paused`를 남긴다. 로컬의 긴급 알람은 이 로그 하나만 본다. 분류하지 못한 오류(`UNKNOWN`)는 한 건부터 확인 필요로 알린다(GitHub 이슈 #92).
나머지 필터는 실패한 수신 한 번을 1로 센다.

| Metric Filter (`scrolit-dev-` 생략) | 로그 그룹 | 세는 로그 | 알람 |
| --- | --- | --- | --- |
| `poller-paused` | `/scrolit/dev/poller` | `poller_paused` | 긴급 |
| `summarizer-generation-auth-failed` | `/aws/lambda/scrolit-dev-summarizer` | `summarizer_failure`, `LLM_AUTH_FAILED` | 긴급 |
| `summarizer-verification-auth-failed` | `/aws/lambda/scrolit-dev-summarizer` | `summarizer_failure`, `JEV_AUTH_FAILED` | 긴급 |
| `poller-unknown-failure` | `/scrolit/dev/poller` | `poller_failure`, `UNKNOWN` | 확인 필요 |

알람은 Metric Filter와 이름이 같고, 첫 줄에서 `ALARM`이 되며 약 30분 동안 일치하는 줄이 없으면 `OK`로 돌아온다. 패턴 전문, 첫 조치,
Logs Insights 쿼리는 [알람 대응표](../../report/2026-12-19-postmortem/current-alarm-list.md#3-요약)에 있다.

- **`default_value`를 넣지 않는다.** 커스텀 메트릭은 값이 있는 시간만 과금된다. 0을 계속 보내면 오류가 없어도 요금이 나온다.
- **`dimensions`에 `article_id`, `message_id`, URL을 넣지 않는다.** 값마다 메트릭이 하나씩 생긴다. 개별 기사는 Logs Insights로 찾는다.
- **그래프가 비어 있거나 알람이 `OK`여도 정상이라고 단정하지 않는다.** 로그가 끊겨도 같은 모습이다. 원문 큐 나이 알람을 함께 본다.

2026-12-26(KST)에 1~3을, 12월 28일에 4를 마쳤다([전환 기록](#전환-기록-2026-12-26)). 4의 요약 Lambda는 시험 로그로 확인했다. 요약 Lambda의 코드를 바꾸면 2를 다시 한다. 적용 순서:

1. `terraform plan`에서 Metric Filter 4개와 알람 3개가 추가되고 삭제나 교체가 없는지 본다. `/aws/lambda/scrolit-dev-summarizer`
   로그 그룹은 이미 이 state에 있어 import하지 않는다(2026-12-22 확인). `/scrolit/dev/poller`가 아직 없으면 같은 apply에서 만들어진다.
2. **요약 Lambda 이미지를 다시 빌드해 push하고 함수를 갱신한다.** 이전 이미지는 일반 텍스트 로그를 쓰므로 필터에 걸리지 않는다.
   함수는 `image_uri` 변경을 무시하므로 apply만으로는 바뀌지 않는다. 빌드 명령은
   [poller README](../../summary-pipeline/poller/README.md#openrouter-백엔드-및-fallback-lambda-실행)에 있다. push한 뒤의 함수 갱신과
   `deployed` 태그 이동은 [크롤러 Lambda](#크롤러-lambda)의 절차에서 저장소를 `scrolit/dev/summarizer`, 함수를 `scrolit-dev-summarizer`로 바꿔 따른다.
3. GPU 호스트에서 compose를 다시 빌드해 띄우고 `/scrolit/dev/poller`에 로그가 들어오는지 확인한다.
   `poller_paused`는 새 이미지부터 남는다.
4. 로컬과 Lambda에서 인증 실패를 하나씩 재현해 해당 알람만 `ALARM`이 되는지, 30분쯤 뒤 `OK`로 돌아오는지 확인한다.

### 로그 대시보드와 공유

`dashboard.tf`의 `scrolit-dev-app-logs` 대시보드는 컨테이너마다 Logs Insights 표를 하나씩
보여 준다. 스트림 이름 접두사(`scrollhaejo-backend/`, `scrollhaejo-db/`)로 컨테이너를 나눈다.

| 리소스 | 내용 |
| --- | --- |
| `aws_cloudwatch_dashboard.app_logs` | 위에서부터 Spring 전체(높이의 절반), Spring `ERROR`만, Postgres 로그 표. 각각 최근 1000줄. 로그 줄 앞의 시각은 `@timestamp`와 겹치므로 버리고, 레벨(`level`)과 Spring 애플리케이션 이름(`app`)을 열로 뺀다. 나머지는 `message` 열에 그대로 나온다. 형식이 다른 줄(Spring 배너 등)은 `message`에 원문이 나온다 |
| `aws_iam_role_policy.app_log_dashboard_sharing` | 공유 역할에 이 로그 그룹의 쿼리 권한을 붙인다. `var.app_log_dashboard_sharing_role_name`이 비어 있으면 만들지 않는다 |

AWS 계정이 없는 사람에게는 콘솔의 대시보드 공유(지정한 이메일)로 보여 준다. 공유에는
API가 없어서 Terraform으로 관리하지 않는다. 공유하면 AWS가 Cognito와 IAM 역할
(`/service-role/CWDBSharing-ReadOnlyAccess-...`)을 만든다. 이 역할의 기본 정책에는 대시보드와
메트릭 권한만 있어서, 로그 권한을 붙이기 전에는 공유받은 사람에게 로그 위젯이 권한 오류로 보인다.

처음 공유하거나 다시 공유할 때:

1. `terraform apply`로 대시보드를 만든다.
2. 콘솔에서 대시보드 > 작업 > 대시보드 공유 > 지정한 이메일로 공유한다.
3. 공유 화면의 "리소스"에 나오는 IAM 역할 이름을 `variables.tf`의
   `app_log_dashboard_sharing_role_name` 기본값에 적고 다시 `apply`한다.
4. 시크릿 창에서 공유 링크로 로그인해 로그 표가 보이는지 확인한다.

- 공유 리소스는 계정 단위와 대시보드 단위로 나뉜다.
  - 계정에 하나(`us-east-1`, 첫 공유 때 생성): Cognito user pool과 identity pool
    `CloudWatchDashboardSharing`. 공유한 이메일은 이 user pool의 사용자가 된다. 같은 이메일로
    다른 대시보드를 공유하면 회원가입 없이 같은 계정으로 들어간다.
  - 대시보드마다 하나: user pool 그룹 `CW:<대시보드 이름>`과, 그 그룹에 연결된 역할
    `CWDBSharing-ReadOnlyAccess-XXXXXXXX`. identity pool이 로그인 토큰의 그룹으로 역할을 고른다.
    자동으로 붙는 관리형 정책은 그 대시보드 ARN만 가리킨다.
- 대시보드를 지우고 다시 만들어 공유하면 역할 이름이 바뀌므로 3번을 다시 한다. 지금 역할은
  `CWDBSharing-ReadOnlyAccess-FAAXY9RC`이다. 대시보드를 지워도 그 역할은 남으니 따로 지운다.
  Cognito pool은 모든 공유가 함께 쓰므로 지우지 않는다.
- 대시보드를 콘솔에서 고치면 다음 `apply`가 `dashboard.tf` 내용으로 덮어쓴다. 고친 결과를
  남기려면 "작업 > 소스 보기/편집"의 JSON을 `dashboard.tf`에 옮긴다.
- 공유받은 사람은 이 그룹의 로그 원문을 읽을 수 있다. 기본 정책의 `cloudwatch:GetMetricData`는
  리소스를 좁힐 수 없어서 계정의 다른 메트릭도 조회할 수 있다.
- 공유 역할과 Cognito 리소스는 Terraform 밖에 있어서 `default_tags`가 붙지 않고
  `terraform destroy`로 지워지지 않는다. 공유를 끝내면 콘솔에서 직접 정리한다.

## 알람 전달 (incident.io와 Slack)

뉴스 파이프라인 알람 20개는 모두 `ALARM`과 `OK`를 전용 SNS 토픽 `scrolit-dev-incident-io-alarms`로 보낸다(`alerting.tf`).
incident.io가 HTTPS로 구독해 등급별 Slack 채널에 올리고, 긴급이면 담당자를 호출한다. 개인 이메일로는 보내지 않는다(GitHub 이슈 #81).

> **2026-12-26(KST)에 전환했다.** 알람 15개가 모두 이 토픽을 쓰고, 예전 이메일 토픽과 구독은 삭제했다.
> 실제 진행과 남은 시험은 [전환 기록](#전환-기록-2026-12-26)에 있다.

| 설정 | 값 | 이유 |
| --- | --- | --- |
| 구독 | `https`, `endpoint_auto_confirms = true` | incident.io가 구독을 스스로 확인한다. 확인되지 않으면 apply가 실패한다 |
| 원시 메시지 전달 | 끔(`raw_message_delivery = false`) | incident.io가 SNS 봉투 안의 메시지를 읽는다 |
| 토픽 암호화 | 하지 않음 | CloudWatch는 AWS 관리형 키(`alias/aws/sns`)로 암호화한 토픽에 게시하지 못한다 |
| 엔드포인트 | `var.incident_io_sns_endpoint`(sensitive, 기본값 없음) | URL에 토큰이 들어 있다. `terraform.tfvars`에만 적는다 |

**토큰이 드러나는 곳을 조심한다.** plan 화면에는 가려지지만 state와 저장한 plan 파일에는 평문으로 남는다. SNS 콘솔의 구독 화면과
`list-subscriptions-by-topic`의 기본 출력에도 URL이 그대로 나온다. 화면을 공유하거나 이슈에 붙이지 않는다. 노출됐다면 incident.io에서
소스를 새로 만들고 `terraform.tfvars`를 바꿔 apply한다. 구독만 교체되고 알람은 바뀌지 않는다.

**알람을 추가할 때는 세 곳을 함께 맞춘다.** `alarm_actions`와 `ok_actions`, `alarm_description` 앞의 등급(`[Urgent]`, `[Review]`, `[Info]`),
[알람 대응표](../../report/2026-12-19-postmortem/current-alarm-list.md)다. incident.io 규칙은 이 등급으로 채널을 나누므로 고치지 않아도 된다.
`ok_actions`가 빠지면 Alert가 해제되지 않고, 등급이 빠지면 `#확인-필요`로 간다. `summarizer-fallback-off`만 이름으로 구분하므로,
이 알람의 이름을 바꾸면 규칙도 고친다. 채널, 호출, 속성 설정은 [알림 대응 안내서](../../report/2026-12-19-postmortem/incident-io-guide.md)에, 전체 구조는
[알람 전달 아키텍처](../../report/2026-12-19-postmortem/alerting-architecture.md)에 있다.

폴백 자동 전환은 이 경로를 쓰지 않는다. EventBridge가 알람 상태 변경을 직접 받으므로 SNS나 incident.io가 멈춰도 동작한다.

## incident.io 일괄 전환 런북

### 전환 기록 (2026-12-26)

**전환을 마쳤으므로 아래 절차를 다시 실행하지 않는다.** 전환 때의 순서와 시험 방법을 남겨 둔 것이다. 시각은 KST다.

| 단계 | 결과 |
| --- | --- |
| 새 토픽과 구독 | 먼저 만들었다. 구독 확인 완료, 원시 메시지 전달 꺼짐 |
| 일괄 전환 | 06:05쯤 apply. 추가 9, 변경 14, 삭제 2 |
| 전환 뒤 조회 | 알람 15개의 두 작업이 모두 새 토픽을 가리킨다. SNS 전송 실패 0건, `terraform plan`은 `No changes` |
| 폴백 자동 전환 | EventBridge 규칙은 `ENABLED`, 매핑은 `Disabled`로 전환 전과 같다 |
| 요약 Lambda | 06:27에 JSON 로그를 쓰는 이미지를 배포했다. 빈 요청으로 시작과 SSM 키 읽기를 확인했다 |
| 로컬 로그 | Fluent Bit를 켜고 로그 파일과 `/scrolit/dev/poller`를 비교했다. 11,900줄이 유실과 중복 없이 같았다 |

런북과 다르게 한 것:

- **#87을 따로 적용하지 않고 #81과 함께 적용했다.** 그래서 `poller-jev-auth-failed`는 AWS에 만들어진 적이 없고, 4단계의 기대 변경 표와 개수가 다르다.
- 테스트 알람을 만들지 않고 `send-alarm-to-incident-io.sh`로 운영 알람 이름의 시험 메시지를 보냈다. `#정보` 알림이 열리고 `OK`에 자동 해제되는 것,
  긴급 알림이 triage 상태의 Incident를 만드는 것을 확인했다.
- 채널 규칙은 `#긴급`과 `#정보`의 `AlarmName`만 적고, 나머지를 모두 `#확인-필요`로 보내도 된다. 이름이 빠져도 알림이 사라지지 않는다.

12월 28일에 규칙을 `AlarmName` 목록에서 등급 기준으로 바꾸고, `확인 필요`와 `정보`도 낮에 호출하게 했다.
시험한 것과 남은 시험은 [알림 대응 안내서](../../report/2026-12-19-postmortem/incident-io-guide.md#시험한-것과-하지-않은-것)에 있다. 그 밖에 남은 시험은 다음과 같다.

- [x] `summarizer-*-auth-failed`가 울리고 복귀하는지. 12월 28일에 시험 로그로 확인했다(#87). 실제 키를 고장 내지는 않았다. `poller-paused`는 12월 26일 키 만료 때 울리고 복귀했다

### 전환 절차

순서는 **준비 → 새 경로만 먼저 만들기 → 시험 → 일괄 전환 → 대조**다. 시험을 마칠 때까지 운영 알람은 기존 이메일로 온다.
전환 뒤에는 이메일이 남지 않으므로, 3단계에서 하나라도 통과하지 못하면 4단계로 넘어가지 않는다.

모든 명령은 `infra/dev`에서 관리자 자격증명으로 실행한다. `aws`, `jq`, `terraform`이 필요하다.

```bash
export REGION=ap-northeast-2
```

### 1. 준비

- [ ] **#35, #33, #87을 먼저 적용하고 검증한다.** #81 코드에는 #87의 알람도 들어 있어, 먼저 적용하지 않으면 시험하지 않은 알람이 전환과
      함께 생긴다. #81 변경 직전 커밋(`5b91645`)을 체크아웃해 적용한다. **2단계를 시작한 뒤에는 이 커밋으로 apply하지 않는다.** 새 토픽이 지워진다.
      이 커밋의 로컬 요약기 알람은 `poller-jev-auth-failed`이고, 4단계에서 `poller-paused`로 바뀐다.
- [ ] incident.io에 AWS SNS 소스를 만든다. 중복 제거(Deduplication key)는 `Automatic`으로 둔다.
- [ ] Slack에 `#긴급`, `#확인-필요`, `#정보`를 만들고 incident.io를 연결한다.
- [ ] `terraform.tfvars`에 소스 화면의 Endpoint를 추가한다. `alarm_emails`는 이때 지운다. 남아 있어도 선언되지 않은 변수라는 경고만 나온다.
- [ ] **`terraform.tfvars`의 `summarizer_fallback_auto_toggle_enabled = true`를 그대로 둔다.** 기본값이 `false`라 이 줄이 빠지면 전환 apply가
      폴백 자동 제어를 끈다.

```hcl
# terraform.tfvars (Git이 무시한다)
incident_io_sns_endpoint = "<incident.io AWS SNS 소스의 Endpoint>"
```

### 2. 새 토픽과 구독만 먼저 만든다

```bash
terraform plan -target=aws_sns_topic_subscription.incident_io -out=stage.tfplan
```

**`2 to add, 0 to change, 0 to destroy`여야 한다.** 다르면 멈춘다. 운영 알람과 이메일은 이 단계에서 바뀌지 않는다.

```bash
terraform apply stage.tfplan; rm -f stage.tfplan   # plan 파일에 토큰이 들어 있다

export TOPIC="$(terraform output -raw incident_io_sns_topic_arn)"
SUB="$(aws sns list-subscriptions-by-topic --region "$REGION" --topic-arn "$TOPIC" \
  --query 'Subscriptions[0].SubscriptionArn' --output text)"
aws sns get-subscription-attributes --region "$REGION" --subscription-arn "$SUB" \
  --query 'Attributes.{Protocol:Protocol,Raw:RawMessageDelivery,Pending:PendingConfirmation}'
```

`https`, `false`, `false`가 나와야 한다. `Endpoint`는 토큰이 있으므로 조회하지 않는다.

### 3. 테스트 알람으로 시험한다

#### 테스트 알람 만들기

지표가 없는 임시 알람이다. `treat-missing-data ignore`라서 손으로 바꾼 상태가 유지된다. 긴급은 서로 다른 장애를 흉내 내도록 두 개 만든다.

```bash
make_test_alarm() {   # make_test_alarm <이름> <등급>
  aws cloudwatch put-metric-alarm --region "$REGION" --alarm-name "scrolit-dev-incident-io-test-$1" \
    --alarm-description "[$2] Impact: none, this is a test. First action: none. Dashboard: https://$REGION.console.aws.amazon.com/cloudwatch/home?region=$REGION#dashboards/dashboard/scrolit-dev-pipeline" \
    --namespace ScrolIT/AlertTest --metric-name NeverPublished --statistic Maximum \
    --period 60 --evaluation-periods 1 --threshold 1 \
    --comparison-operator GreaterThanOrEqualToThreshold --treat-missing-data ignore \
    --alarm-actions "$TOPIC" --ok-actions "$TOPIC"
}
make_test_alarm urgent-1 Urgent; make_test_alarm urgent-2 Urgent
make_test_alarm review Review;   make_test_alarm info Info

set_test() {          # set_test <이름> <ALARM|OK>
  aws cloudwatch set-alarm-state --region "$REGION" --alarm-name "scrolit-dev-incident-io-test-$1" \
    --state-value "$2" --state-reason "incident.io test"
}
```

`set_test`는 상태가 실제로 바뀔 때만 알림을 보낸다. **운영 폴백 알람에는 `set-alarm-state ALARM`을 쓰지 않는다.** EventBridge가 실제 폴백을 켜거나 끈다.

#### 채널 규칙

> 전환할 때 쓴 규칙이다. 지금 규칙은 [알림 대응 안내서](../../report/2026-12-19-postmortem/incident-io-guide.md#규칙)에 있다.

| 규칙 | `AlarmName` (`scrolit-dev-` 생략) | 동작 |
| --- | --- | --- |
| `#긴급` | `summarizer-errors`, `news-store-store-failed`, `news-crawled-old-messages`, `poller-paused`, `summarizer-generation-auth-failed`, `summarizer-verification-auth-failed` | 채널 게시, 담당자 호출, Incident 생성 |
| `#확인-필요` | `crawler-errors`, `news-crawled-dlq-not-empty`, `news-summarized-dlq-not-empty`, `news-summarized-old-messages` | 채널 게시. 호출하지 않는다. Incident 자동 생성 여부는 시험하고 정한다 |
| `#정보` | `summarizer-fallback-on`, `summarizer-fallback-off`, `crawler-fetch-blocked`, `crawler-feed-errors`, `crawler-feeds-stale` | 채널 게시만 |

시험하는 동안 각 규칙에 같은 등급의 테스트 알람 이름을 더한다. `fallback-off`는 큐가 짧은 평소에 `ALARM`이다. `#정보`에 Alert가 오래 열려 있어도 장애가 아니다.

**어느 규칙에도 걸리지 않은 Alert가 보이는지도 확인한다.** 이름을 잘못 적으면 오류 없이 채널에서만 빠진다.

#### 메시지 템플릿

| 항목 | 값 |
| --- | --- |
| 환경 | `dev` (이 소스는 dev 전용이다) |
| 영향 | `AlarmDescription`의 `Impact:` |
| 관측값, 조건 | `NewStateReason`. 관측값과 임계값이 함께 들어 있다 |
| 발생 시각(KST) | `StateChangeTime`. **UTC로 온다.** KST로 표시되는지 실제 메시지에서 확인한다 |
| 첫 조치 | `AlarmDescription`의 `First action:` |
| 대시보드 링크 | `AlarmDescription`의 `Dashboard:` |

SNS 메시지의 JSON 필드는 incident.io에서 `MessageJSON.<필드>`로 접근한다. 제목은 기본값이 SNS 제목(`ALARM: "<알람 이름>" in ...`)이다.
링크를 눌러 대시보드가 열리는지, 메시지에 계정 ID가 노출되지 않는지도 본다.

#### 시험 목록

간격 15분과 1시간은 제안값이다. 시험할 때는 짧게 줄이고(미해결 반복의 최솟값은 5분) 끝나면 정한 값으로 되돌린다.

| # | 확인할 것 | 방법 | 기대 결과 |
| --- | --- | --- | --- |
| 1 | 채널 구분과 해제 | `set_test urgent-1 ALARM`, `review`, `info`도 같게. 이어서 모두 `OK` | 맞는 채널에만 온다. 호출은 긴급만. `OK`에 같은 Alert가 해제된다 |
| 2 | 운영 알람 이름 14개의 규칙 | 아래 [운영 알람 이름 시험](#운영-알람-이름-시험). `poller-paused`는 4단계 뒤에 시험한다 | 14개 모두 표의 채널에 온다 |
| 3 | 메시지 템플릿 | 1번 메시지 | 위 표의 항목이 모두 있고 시각이 KST다 |
| 4 | 미확인 재호출 | `urgent-1`을 `ALARM`으로 두고 응답하지 않는다 | 정한 간격(제안 15분)에 다시 호출한다 |
| 5 | `Snooze` | 호출을 `Snooze`한다 | 그 시간 동안 멈췄다가 다시 호출한다 |
| 6 | 인수 후 미해결 재호출 | `Repeat if the alert is not resolved`를 켜고 `Acknowledge`한 뒤 `ALARM`을 유지한다 | 정한 간격(제안 1시간)에 다시 호출한다 |
| 7 | 같은 장애의 반복 | `urgent-1`을 `ALARM` → `OK` → `ALARM` | 열려 있는 Incident에 묶이는지, 새로 생기는지 기록하고 묶음 규칙을 정한다 |
| 8 | 서로 다른 장애의 동시 발생 | `urgent-1`과 `urgent-2`를 연달아 `ALARM` | Alert가 두 개이고 하나로 합쳐지지 않는다 |
| 9 | 중복 전달 | `urgent-1`이 `ALARM`일 때 `./send-alarm-to-incident-io.sh scrolit-dev-incident-io-test-urgent-1 ALARM`을 두 번 | Alert와 호출이 늘지 않는다 |
| 10 | 역순 전달 | `urgent-1`이 닫힌 상태에서 같은 스크립트로 `OK`, `ALARM` 순서로 보낸다 | `OK`만으로 Alert가 생기지 않는다. 뒤늦은 `ALARM`은 열린 채 남을 수 있다. 문서에 없는 동작이므로 결과를 기록한다 |
| 11 | 인수 전 `OK` | `ALARM` 뒤 `Acknowledge`하지 않고 `OK` | 호출이 멈추고 Alert가 해제된다. **Incident는 남는다** |
| 12 | 인수 후 `OK` | Incident를 수락한 뒤 `OK` | Alert만 해제되고 **Incident는 열려 있다** |
| 13 | 종료 후 재발 | `Close Incident` 뒤 다시 `ALARM` | 새 Alert와 호출이 생긴다 |
| 14 | Slack 장애 시 호출 | 담당자의 호출 수단에 전화나 앱 푸시를 넣고, Slack 알림을 끈 상태로 `urgent-1`을 `ALARM` | Slack 없이도 호출이 온다 |

- **11번과 12번이 자동 취소 방지 시험이다.** Incident 자동 생성 설정의 `Decline triage incidents if the linked alerts are resolved`를 끈다.
  켜져 있으면 수락하지 않은 Incident가 `OK`와 함께 취소돼 장애 기록이 사라진다.
- **6번의 반복은 최초 호출부터 7일이 지나면 멈춘다.** 그 뒤에는 아무도 부르지 않는다. 닫히지 않은 Incident 목록을 누가 언제 점검할지 정한다.
- 무료 플랜에서 되지 않는 기능이 있으면 이슈에 남기고 전환 전에 대안을 정한다.

#### 운영 알람 이름 시험

운영 알람의 이름으로 시험 메시지를 보낸다. [`send-alarm-to-incident-io.sh`](send-alarm-to-incident-io.sh)는 SNS에만 게시하므로 CloudWatch 상태가 바뀌지 않고 폴백도 움직이지 않는다.
메시지의 사유에 `TEST`가 들어가고, 12월 28일부터는 알람 이름 앞에 `[TEST]`도 붙는다. **긴급 5개는 담당자를 실제로 호출하므로 미리 알린다.** 전환 전이라 설명은 예전 문구로 온다.
전환할 때 지워지는 `poller-jev-auth-failed`는 규칙에 없으므로 뺀다.

```bash
NAMES="$(aws cloudwatch describe-alarms --region "$REGION" --alarm-name-prefix scrolit-dev- --output json |
  jq -r '.MetricAlarms[].AlarmName | select((startswith("scrolit-dev-incident-io-test-") or . == "scrolit-dev-poller-jev-auth-failed") | not)')"
wc -l <<<"$NAMES"   # 14
for name in $NAMES; do ./send-alarm-to-incident-io.sh "$name" ALARM; done
# 채널을 확인한 뒤 모두 해제한다
for name in $NAMES; do ./send-alarm-to-incident-io.sh "$name" OK; done
```

#### 정리

```bash
aws cloudwatch delete-alarms --region "$REGION" --alarm-names \
  scrolit-dev-incident-io-test-{urgent-1,urgent-2,review,info}
```

규칙에서 테스트 알람 이름을 빼고, 시험으로 열린 Alert와 Incident를 모두 닫고, 줄였던 재호출 간격을 되돌린다.

### 4. 일괄 전환

전환 직전의 상태를 남긴다. 5단계에서 같은 터미널의 변수와 함수를 쓴다.

```bash
active_alarms() {
  aws cloudwatch describe-alarms --region "$REGION" --alarm-name-prefix scrolit-dev- --state-value ALARM \
    --query 'MetricAlarms[].[AlarmName]' --output text | sort
}
fallback_state() {
  aws events describe-rule --region "$REGION" --name scrolit-dev-summarizer-fallback-toggle-alarm --query State --output text
  aws lambda get-event-source-mapping --region "$REGION" \
    --uuid "$(terraform output -raw summarizer_fallback_mapping_uuid)" --query State --output text
}
active_alarms | tee /tmp/alarms-before.txt
fallback_state        # 예: ENABLED, Disabled
```

plan을 저장하고 바뀌는 리소스를 확인한다. 아래 명령은 이메일 주소를 가린다.

```bash
terraform plan -out=switch.tfplan
terraform show -json switch.tfplan | jq -r '.resource_changes[] | select(.change.actions != ["no-op"])
  | "\(.change.actions | join(",")) \(.address | sub("\\[\"[^\"]*@[^\"]*\"\\]"; "[<email>]"))"' | sort
```

| 기대하는 변경 | 개수 |
| --- | --- |
| `update aws_cloudwatch_metric_alarm...` (작업과 설명) | 14 |
| `delete`, `create aws_cloudwatch_metric_alarm.runtime_error[...]` (`poller-jev-auth-failed`를 지우고 `poller-paused`를 만든다) | 1씩 |
| `delete`, `create aws_cloudwatch_log_metric_filter.runtime_error[...]` (위와 같은 이름) | 1씩 |
| `update aws_cloudwatch_dashboard.pipeline` | 1 |
| `delete aws_sns_topic.news_dlq_alarm` | 1 |
| `delete aws_sns_topic_subscription.news_dlq_alarm[<email>]` | 구독한 주소 수 |

- **알람에 위의 `delete` 하나와 `create` 하나 말고 다른 `create`나 `delete`가 있으면 멈춘다.** `create`가 더 많거나 `poller-jev-auth-failed`의 `delete`가 없으면 #87을 먼저 적용하지 않았다는 뜻이다.
- **`aws_cloudwatch_event_rule.summarizer_fallback_alarm`, `aws_cloudwatch_event_target.summarizer_fallback_toggle`, `aws_lambda_function.summarizer_fallback_toggle`은
  목록에 없어야 한다.** 규칙이 보이면 `terraform.tfvars`의 `summarizer_fallback_auto_toggle_enabled`부터 확인한다.

```bash
export SINCE="$(date -u +%FT%TZ)"
terraform apply switch.tfplan; rm -f switch.tfplan
```

Terraform은 예전 토픽을 지운 뒤 알람을 바꾼다. **그 사이에 바뀐 상태는 어디에도 전달되지 않는다.** apply가 중간에 실패하면 바로 다시 실행하고, 끝나면 반드시 5단계로 확인한다.

모든 알람의 두 작업이 새 토픽만 가리키는지 본다. `total`과 `wired`가 모두 15여야 한다.

```bash
aws cloudwatch describe-alarms --region "$REGION" --alarm-name-prefix scrolit-dev- --output json |
  jq --arg t "$TOPIC" '.MetricAlarms | {total: length,
    wired: map(select(.AlarmActions == [$t] and .OKActions == [$t] and .ActionsEnabled)) | length}'
```

#### 새 알람 이름 시험

전환으로 생긴 `poller-paused`가 `#긴급`에 오는지 본다. 담당자를 호출한다. 이미 `ALARM`이면 실제 알림으로 확인하고 `OK`를 보내지 않는다.

```bash
./send-alarm-to-incident-io.sh scrolit-dev-poller-paused ALARM
./send-alarm-to-incident-io.sh scrolit-dev-poller-paused OK    # 채널을 확인한 뒤 해제한다
```

#### 폴백 자동 제어 확인

`fallback_state`의 결과가 전환 전과 같은지 본다. 매핑은 그 사이 알람이 울렸다면 달라질 수 있다.

실제 동작은 **메인 큐 대기가 20건 이하이고 매핑이 `Disabled`일 때** 시험한다. OFF 알람을 `OK`로 바꾸면 곧 실제 상태인 `ALARM`으로 돌아오고,
EventBridge가 전환 Lambda를 호출한다. 매핑이 이미 꺼져 있어 아무것도 바뀌지 않는다.

```bash
aws cloudwatch set-alarm-state --region "$REGION" --alarm-name scrolit-dev-summarizer-fallback-off \
  --state-value OK --state-reason "fallback toggle check after the incident.io switch"
sleep 120
aws logs tail /aws/lambda/scrolit-dev-summarizer-fallback-toggle --region "$REGION" --since 5m
```

로그에 `already Disabled`가 나오고 `#정보`에 OFF 알람의 `ALARM`이 와야 한다. ON은 폴백 비용이 생기므로 손으로 울리지 않는다. 다음에 자연히 울릴 때 매핑이 `Enabled`가 되는지 확인한다.

### 5. 활성 알람과 수신 목록 대조

**CloudWatch는 상태가 바뀔 때만 알린다.** 전환 전부터 `ALARM`이던 알람은 새 토픽으로 오지 않으므로 직접 등록한다. 12월 22일(UTC) 조회 때 원문 DLQ 알람이 11월부터 `ALARM`이었다.

```bash
active_alarms | tee /tmp/alarms-after.txt
diff /tmp/alarms-before.txt /tmp/alarms-after.txt   # 전환하는 동안 바뀐 알람. 지워진 poller-jev-auth-failed가 빠지는 것은 정상이다

# 전환 뒤 새 토픽으로 나간 알림: 시각, 알람, 게시 결과, 상태
aws cloudwatch describe-alarm-history --region "$REGION" --history-item-type Action \
  --start-date "$SINCE" --end-date "$(date -u +%FT%TZ)" --output json |
  jq -r --arg t "$TOPIC" '.AlarmHistoryItems[] | . as $i | (.HistoryData | fromjson)
    | select(.notificationResource == $t)
    | [$i.Timestamp, $i.AlarmName, .actionState, ((.publishedMessage // "null") | fromjson | .default // "{}" | fromjson | .NewStateValue // "-")] | @tsv' |
  tee /tmp/alarms-sent.tsv

# 지금 ALARM인데 새 토픽으로 나간 적이 없는 알람
comm -23 /tmp/alarms-after.txt <(awk -F'\t' '$3 == "Succeeded" && $4 == "ALARM" {print $2}' /tmp/alarms-sent.tsv | sort -u) |
  tee /tmp/alarms-missing.txt
```

빠진 알람을 등록한다. 실제 알림과 `AlarmName`이 같아서 나중에 CloudWatch가 `OK`를 보내면 자동으로 해제된다. 긴급 알람이 있으면 담당자를 호출한다.

```bash
while read -r name; do ./send-alarm-to-incident-io.sh "$name" < /dev/null; done < /tmp/alarms-missing.txt
```

- [ ] `/tmp/alarms-after.txt`와 incident.io의 열린 Alert 목록이 같다. **SNS 게시 성공은 incident.io 수신을 뜻하지 않는다.** 반드시 incident.io 화면과 대조한다.
- [ ] 반대로 incident.io에만 열려 있는 Alert가 없다. 있으면 CloudWatch 상태가 `OK`인지 확인하고 해제한다.
- [ ] 구독의 `NumberOfNotificationsFailed`(`AWS/SNS`, 차원 `TopicName`)가 늘지 않는다.
- [ ] 이메일 토픽이 사라졌다. `aws sns list-topics --region "$REGION" --query "Topics[?contains(TopicArn, 'news-crawled-dlq-alarm')] | length(@)"`가 0이다.
- [ ] `terraform plan`이 `No changes`다.
- [ ] [알람 대응표](../../report/2026-12-19-postmortem/current-alarm-list.md)의 배포 상태와 이 문서의 "아직 적용하지 않았다" 안내를 고친다.

### 되돌리기

새 경로가 알림을 받지 못하면 먼저 incident.io 소스와 구독을 고친다. 고치는 동안은 `active_alarms`를 직접 확인한다. 이메일로 되돌리려면 `5b91645`와 `alarm_emails`로
apply해야 하고, 구독 확인 메일의 링크를 다시 눌러야 한다.

## 태그

provider `default_tags`로 태그를 붙일 수 있는 모든 리소스에 자동 적용된다.

| 키 | 값 |
| --- | --- |
| `project` | `scrolit` (`var.project`) |
| `stage` | `dev` (`var.stage`) |
| `managed_by` | `terraform` |

리소스별 `Name` 태그는 `<project>-<stage>-<리소스>` 형식으로 따로 붙는다.
`aws_route_table_association`, `aws_iam_role_policy_attachment`는 AWS가 태그를
지원하지 않는 리소스라 제외된다.

`project`와 `stage` 태그는 접근 제어에도 쓰인다. `bootstrap/` 의 앱 배포 역할이
`ssm:SendCommand` 대상을 이 두 태그로 좁히므로, 태그 키를 바꾸면 배포가
동작하지 않는다.

## 원격 state

state는 S3 백엔드에 저장하며, 버킷 이름은 코드에 넣지 않고
Git이 무시하는 `infra/backend.hcl`로 넘긴다(`backend.hcl.example`을 복사해 만든다).
apply는 로컬에서 관리자 자격증명으로 한다. `versions.tf`의
`backend "s3"` 블록은 `bucket`을 비워둔 partial configuration이다.
`-backend-config`를 빠뜨리면 `init`이 버킷 이름을 대화형으로 묻는다.

incident.io 엔드포인트(`var.incident_io_sns_endpoint`)는 기본값이 없다. URL의 토큰이 저장소에 남지 않도록
Git이 무시하는 `terraform.tfvars`에 적는다. `plan`과 `apply`가 이 파일을 자동으로
읽고, 파일이 없으면 실행할 때마다 값을 묻는다.

**#81 이전부터 쓰던 `terraform.tfvars`는 직접 고친다.** `alarm_emails` 줄을 지우고 `incident_io_sns_endpoint`를 추가한다.
`summarizer_fallback_auto_toggle_enabled` 같은 나머지 값은 그대로 둔다. 빠뜨리면 기본값이 적용돼 폴백 자동 전환이 꺼진다.
새 워크트리에는 `terraform.tfvars`와 `../backend.hcl`이 없으므로 기존 작업 디렉터리에서 복사한다.

```bash
cp terraform.tfvars.example terraform.tfvars   # 처음 만들 때만. incident.io 엔드포인트를 채운다
terraform init -backend-config=../backend.hcl
terraform plan
terraform apply
```

- `key`: `dev/terraform.tfstate`
- `region`: `ap-northeast-2`
- 잠금: S3 네이티브 락(`use_lockfile = true`, Terraform 1.10+). DynamoDB 테이블 불필요.

## 인스턴스 접속

SSH 키가 없고 보안그룹은 CloudFront에서 오는 80만 열려 있으므로 접속은 SSM
Session Manager로 한다.
AL2023 AMI에는 SSM Agent가 기본 포함되어 있고, 인스턴스에 붙은 IAM 역할에
`AmazonSSMManagedInstanceCore`가 연결되어 있어 별도 설정 없이 동작한다.
아웃바운드 HTTPS로 SSM 엔드포인트에 접근하므로 인바운드 규칙 추가는 필요 없다.

```bash
aws ssm start-session --region ap-northeast-2 --target <instance-id>
```

인스턴스 ID는 `terraform output instance_id`, 전체 명령은
`terraform output ssm_start_session_command`로 확인할 수 있다.

팀원은 관리자 자격증명 대신 `scrolit-dev-operator` 유저(`iam_operator_user.tf`)의 액세스
키로 접속한다. 관리자가 `create-operator-access-key.sh`로 키를 발급해 전달하고,
팀원은 리포지토리 루트의 `scripts/dev-shell.sh`로 키를 등록하고 셸을 연다.
절차는 [scripts/README.md](../../scripts/README.md#셸-접속)를 참고한다.

## 액세스 키 발급

IAM 사용자의 액세스 키는 secret이 state에 남지 않도록 Terraform 밖에서
`create-operator-access-key.sh`로 발급한다. 관리자 자격증명으로 `terraform apply`
뒤에 실행한다. 인자는 둘 다 필수다.

| 인자 | 의미 |
| --- | --- |
| `<user-output>` | 사용자 이름을 담은 Terraform output 이름. 스크립트가 자기 디렉터리에서 읽으므로 어느 디렉터리에서 실행해도 된다 |
| `<profile>` | 출력할 credentials 프로파일 이름 |

```bash
# dev operator (iam_operator_user.tf). 팀원에게 전달해 scripts/dev-shell.sh --setup 으로 등록한다.
./create-operator-access-key.sh dev_operator_user_name scrolit-dev > operator-key.txt

# poller (iam_poller_user.tf). poller 컨테이너에 넘긴다.
./create-operator-access-key.sh poller_user_name scrolit-poller > poller-key.txt
```

키는 stdout에 `~/.aws/credentials` 형식으로 나오고, 안내 메시지는 stderr로 나온다.
AWS는 secret을 이때 한 번만 돌려주므로 잃어버리면 키를 지우고 다시 발급한다.
IAM 사용자 하나당 키는 최대 두 개다.

- operator 키는 `dev-shell.sh --setup`이 두 값만 읽어 자기 프로파일(`scrolit-dev`)로
  등록하므로, 파일 안의 프로파일 이름은 영향을 주지 않는다.
- poller 컨테이너에는 두 값을 `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`로,
  리전은 `AWS_REGION=ap-northeast-2`로 넘긴다.
- 키 파일과 env 파일은 커밋하지 않는다. 전달이 끝나면 지운다.

`.terraform.lock.hcl`은 첫 `terraform init` 이후 커밋해서 provider 버전을 고정한다.
