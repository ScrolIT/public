# scripts

dev 서버 배포 경로. 인프라는 리포지토리 루트의 [`infra/`](../infra) 가 관리한다.

```
push to main (backend/**)
  → GitHub Actions: OIDC 로 AWS 역할 assume
  → backend 이미지 빌드 (linux/arm64) → ECR scrolit/dev:backend-<sha>
  → SSM SendCommand → dev 인스턴스에서 scripts/dev-backend.sh 실행
     (루트 docker-compose.yml, docker-compose.dev.yml 을 함께 넘김)
  → docker compose pull / up → /actuator/health 확인
```

## 사전 준비

| 항목 | 값 |
| --- | --- |
| 리포지토리 시크릿 `AWS_ROLE_ARN` | `scrolit-github-actions-app-deploy` 역할 ARN |
| ECR 리포지토리 | `scrolit/dev` (`infra/bootstrap/ecr.tf`) |
| 배포 대상 | SSM 파라미터 `/scrolit/dev/instance-id` 에 저장된 EC2 인스턴스 (`infra/dev/ec2.tf`, `aws_ssm_parameter.instance_id` 리소스가 관리) |

API 서버의 dev 환경은 **단일 EC2 인스턴스**로 구성한다. 배포 워크플로우도
파라미터에 저장된 단일 EC2 인스턴스에만 배포하고 결과를 기다린다. 인스턴스를 여러 대로 늘리려면
대상 조회와 결과 대기 로직을 수정해야 한다.

역할 ARN 은 `infra/bootstrap` 에서 확인한다.

```bash
cd infra/bootstrap && terraform output app_deploy_role_arn
```

이 역할은 `main` 브랜치에서 돈 워크플로우만 assume 할 수 있다.
PR 승인 여부는 OIDC `sub` 클레임에 담기지 않아 IAM 으로 걸 수 없다.
승인을 강제하려면 GitHub Environment 에 required reviewers 를 걸고
`infra/bootstrap/variables.tf` 의 `app_github_subject_patterns` 에 `environment:<name>` 을 추가해야 한다.

## arm64

dev 인스턴스는 `t4g.small`, 즉 Graviton(arm64)이다. x86_64 러너에서 그냥
빌드한 이미지는 인스턴스에서 실행되지 않는다.

`backend/Dockerfile` 의 빌드 스테이지는 `--platform=$BUILDPLATFORM` 로
빌더 아키텍처에 고정돼 있고 런타임 스테이지만 대상 아키텍처를 따른다.
`bootJar` 결과물이 아키텍처 중립이라 가능한 방식이고, 덕분에 Gradle 빌드가
QEMU 에뮬레이션 없이 네이티브로 돈다.

## 인스턴스에서 돌아가는 구성

리포지토리 루트의 `docker-compose.yml` 을 로컬 개발과 서버 배포가 같이 쓴다.
그래서 이 파일을 고치면 서버에도 반영된다(워크플로우 트리거 경로에 포함돼 있다).

파일의 기본값은 로컬 기준이고, 서버에 필요한 값은 `dev-backend.sh` 가 export 해서
덮어쓴다. shell 환경변수가 `.env` 보다 우선한다.

| 변수 | 로컬 기본값 | 서버 값 |
| --- | --- | --- |
| `BACKEND_IMAGE` | `scrollhaejo-backend` (로컬 build 결과) | ECR 이미지 URI |
| `RESTART_POLICY` | `no` | `unless-stopped` |
| `POSTGRES_VOLUME` | `scrollhaejo_scrollhaejo-postgres-data` | `scrollhaejo-postgres-data` |
| `POSTGRES_PORT` | `5432` | `127.0.0.1:5432` |
| `SERVER_PORT` | `8080` | `80` |

변수로 바꿀 수 없는 서버 전용 설정은 `docker-compose.dev.yml` 에 둔다. 지금은 로그
드라이버 설정([컨테이너 로그](#컨테이너-로그) 참고)과 dev 서버용 Spring 프로필
(`SPRING_PROFILES_ACTIVE=dev`)이 들어 있다. 로컬의
`docker compose` 는 `docker-compose.override.yml` 만 자동으로 읽으므로 이 파일은 로컬에
영향이 없다.

워크플로우가 두 파일을 base64 로 감싸 `COMPOSE_B64`, `COMPOSE_DEV_B64` 환경변수로 넘기고,
`dev-backend.sh` 가 `/opt/scrollhaejo/` 아래에 풀어놓은 뒤 두 파일을 `-f` 로 함께 지정해
`docker compose pull` → `docker compose up -d --no-build` 한다. 서버에는
backend 소스가 없으므로 `build:` 는 쓰지 않는다. 이미지가 바뀐 backend 만 다시 만들어지고
설정이 그대로인 db 는 건드리지 않는다.

| 컨테이너 | 내용 |
| --- | --- |
| `scrollhaejo-db` | `postgres:17`, 볼륨 `scrollhaejo-postgres-data` |
| `scrollhaejo-backend` | ECR 이미지, 호스트 80 → 컨테이너 8080 |

둘 다 compose 기본 네트워크(`scrollhaejo_default`)에 붙고, 앱은
`jdbc:postgresql://db:5432/scrollhaejo` 로 접속한다. Flyway 가 DB 보다 먼저 뜨면
기동이 깨지므로 db 의 `pg_isready` healthcheck 가 통과한 뒤에 backend 를 띄운다
(`depends_on: condition: service_healthy`).

서버에서 상태를 볼 때는 compose 파일 위치를 지정한다. `up` 처럼 컨테이너를 다시 만드는
명령에서 `docker-compose.dev.yml` 을 빠뜨리면 로그 드라이버 설정이 빠진 채로 컨테이너가
만들어진다.

```bash
cd /opt/scrollhaejo
sudo docker compose -f docker-compose.yml -f docker-compose.dev.yml ps
sudo docker compose -f docker-compose.yml -f docker-compose.dev.yml logs -f backend
```

### 컨테이너 로그

두 컨테이너의 stdout, stderr 는 Docker 의 `awslogs` 로그 드라이버가 CloudWatch Logs 그룹
`/scrolit/dev/app` 으로 보낸다. 그룹, 보존 기간(14일), 인스턴스 역할의 쓰기 권한은
`infra/dev/logs.tf` 가 만든다. dockerd 가 인스턴스 역할 자격증명으로 직접 보내므로
컨테이너에는 AWS 자격증명이 없다.

| 설정 | 값 | 이유 |
| --- | --- | --- |
| 스트림 이름 | `scrollhaejo-backend/<컨테이너 ID 12자리>` | 재배포할 때마다 새 스트림이 생긴다. 서비스별로는 이름 접두사로 찾는다 |
| `mode` | `non-blocking` | CloudWatch 전송이 막혀도 앱의 로그 쓰기와 요청 처리가 멈추지 않는다. 대신 4MB 버퍼(`max-buffer-size`)가 차면 새 로그를 버린다 |
| `awslogs-datetime-format` | backend `%Y-%m-%dT%H:%M:%S`, db `%Y-%m-%d %H:%M:%S` | 시각으로 시작하지 않는 줄(스택 트레이스 등)을 앞 줄과 합쳐 한 이벤트로 보낸다 |

로컬에서 볼 때는 AWS CLI 로 그룹을 tail 한다.

```bash
aws logs tail /scrolit/dev/app --region ap-northeast-2 --follow \
  --log-stream-name-prefix scrollhaejo-backend
```

인스턴스 안에서는 `docker logs` 도 그대로 쓸 수 있다. Docker 20.10 부터 원격 로그
드라이버를 쓰는 컨테이너도 로컬 캐시(dual logging, 컨테이너당 최대 100MB)에 같은 로그를
남기기 때문이다. 캐시는 컨테이너를 지우면 함께 지워진다.

```bash
sudo docker logs -f scrollhaejo-backend
```

- **로그 그룹이 없으면 컨테이너가 뜨지 않는다.** 드라이버가 그룹을 만들지 않도록
  (`awslogs-create-group` 기본값 `false`) 두었으므로, `infra/dev` 를 apply 하기 전에 이 설정이
  배포되면 `compose up` 이 실패한다.
- CloudWatch 로 아직 보내지 못한 로그는 dockerd 메모리에만 있다. dockerd 가 재시작되면
  그 로그는 사라진다. 하이버네이션은 메모리를 그대로 복원하므로 영향이 없다.
- 로그 설정이 바뀐 배포에서는 backend 뿐 아니라 db 컨테이너도 다시 만들어진다.
  데이터는 볼륨에 있으므로 남지만, 몇 초 동안 DB 가 내려간다.

### docker run 에서 옮겨올 때

`docker run` 으로 배포하던 시절의 컨테이너는 compose 프로젝트 소속이 아니라서
이름이 겹쳐 `up` 이 실패한다. `dev-backend.sh` 는 compose 가 만들지 않은
`scrollhaejo-db` / `scrollhaejo-backend` 를 지우고 다시 만든다. DB 데이터는
볼륨 `scrollhaejo-postgres-data` 에 있으므로 남는다. 서버에서
`POSTGRES_VOLUME` 을 이 이름으로 지정하는 이유다. 로컬 기본값을 그대로 쓰면
compose 가 `scrollhaejo_scrollhaejo-postgres-data` 라는 새 빈 볼륨을 만든다.

기존 `scrollhaejo-db` 가 다른 볼륨을 쓰고 있으면 지우지 않고 배포를 멈춘다.
그 상태로 새로 띄우면 빈 DB 가 떠서 데이터가 사라진 것처럼 보이기 때문이다.
이때는 데이터를 직접 옮겨야 한다.

### DB 비밀번호

`/opt/scrollhaejo/.env` 에 두고 첫 배포 때 `openssl rand` 로 한 번 생성한다.
GitHub 시크릿에도, SSM 명령 이력에도 남지 않는다. compose 는 compose 파일과
같은 디렉터리의 `.env` 를 자동으로 읽으므로 그대로 `POSTGRES_PASSWORD` 로 쓰인다.

주의: 이 파일을 지우면 새 비밀번호가 생성되는데 기존 postgres 볼륨의
비밀번호는 그대로라 인증이 깨진다. 비밀번호를 바꾸려면 파일과 볼륨을
같이 정리하거나 `ALTER USER` 로 직접 맞춰야 한다.

## Compose 플러그인 설치

`dnf install docker` 는 엔진과 CLI 만 설치한다. Compose v2 는 별도 CLI
플러그인이라 따라오지 않는다. 신규 인스턴스는 `infra/dev/user_data.sh` 가
부팅 때 설치하고, **이미 떠 있는 인스턴스에는 아래처럼 한 번 넣어준다.**
user_data 는 최초 부팅 때만 돌기 때문에 infra 를 고쳐도 기존 인스턴스에는
반영되지 않는다. 플러그인이 없으면 `dev-backend.sh` 가 시작하자마자 실패한다.

`scripts/install-compose.sh` 가 설치 스크립트다. AL2023 리포지토리에는
`docker-compose-plugin` 패키지가 없어서 릴리스 바이너리를
`/usr/local/lib/docker/cli-plugins/` 에 넣는다. 멱등하므로 여러 번 돌려도
안전하다.

```bash
instance_id=$(aws ssm get-parameter \
  --name /scrolit/dev/instance-id \
  --query 'Parameter.Value' --output text)

jq -n --rawfile script scripts/install-compose.sh '{commands: [$script]}' \
  > /tmp/ssm-compose.json

command_id=$(aws ssm send-command \
  --document-name AWS-RunShellScript \
  --comment "install docker compose plugin" \
  --instance-ids "$instance_id" \
  --parameters file:///tmp/ssm-compose.json \
  --timeout-seconds 300 \
  --query 'Command.CommandId' --output text)

# 완료까지 몇십 초 걸린다. Status 가 InProgress 면 다시 호출할 것.
aws ssm get-command-invocation \
  --command-id "$command_id" --instance-id "$instance_id" \
  --query '{Status:Status,Out:StandardOutputContent,Err:StandardErrorContent}'
```

`Status: Success` 와 함께 `Docker Compose version v2.x.y` 가 찍히면 된다.
직접 들어가서 확인하려면 `aws ssm start-session` 의 기본 사용자가 `ssm-user` 라
`sudo docker compose version` 으로 봐야 한다.

배포 워크플로우가 쓰는 `scrolit-github-actions-app-deploy` 역할에 이미
`AWS-RunShellScript` 에 대한 `ssm:SendCommand` 권한이 있으므로 IAM 변경은
필요 없다. 다만 그 역할은 `main` 에서만 assume 되므로, 위 명령은 자격증명이
있는 로컬에서 직접 돌리는 것을 전제로 한다.

## 셸 접속

dev 인스턴스에는 SSH 가 없고 SSM Session Manager 로만 들어간다.
`scripts/dev-shell.sh` 가 인스턴스 ID 조회부터 세션 열기까지 한다.
Windows 는 같은 동작의 `scripts/dev-shell.ps1` 을 PowerShell 에서 쓴다.
자격증명은 `scrolit-dev-operator` 유저의 액세스 키로, 인스턴스 ID 조회와
세션 열기만 할 수 있다. 키는 관리자가 `infra/dev/create-operator-access-key.sh`
로 발급해 전달한다.

**처음 한 번만 준비한다.**

```bash
# macOS. 다른 OS 는 AWS 문서의 설치 안내를 따른다.
brew install awscli
brew install --cask session-manager-plugin

# 전달받은 키를 scrolit-dev 프로파일로 등록한다. 등록 직후 키가 유효한지도 확인한다.
scripts/dev-shell.sh --setup operator-key.txt
# age 로 암호화된 키를 받았다면 평문 파일을 남기지 않고 바로 넘긴다.
age -d -i ~/.ssh/id_ed25519 operator-key.age | scripts/dev-shell.sh --setup
```

등록이 끝나면 키 파일은 지운다. 키는 `~/.aws/credentials` 의 `[scrolit-dev]` 에 남는다.

**접속할 때마다 이것만 실행한다.**

```bash
scripts/dev-shell.sh
```

**Windows 는 PowerShell 에서 같은 순서로 한다.**

```powershell
# AWS CLI v2 와 Session Manager 플러그인을 설치한 뒤 PowerShell 을 새로 연다.
#   https://awscli.amazonaws.com/AWSCLIV2.msi
#   https://s3.amazonaws.com/session-manager-downloads/plugin/latest/windows/SessionManagerPluginSetup.exe

# 처음 한 번: 로컬 스크립트 실행 허용(기본값은 막혀 있다)과 키 등록
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
.\scripts\dev-shell.ps1 -Setup operator-key.txt

# 접속할 때마다
.\scripts\dev-shell.ps1
```

`dev-shell.ps1` 은 Windows PowerShell 5.1 이 한글 주석을 CP949 로 읽지 않도록
UTF-8 BOM 으로 저장돼 있다. 편집기가 BOM 을 지우지 않게 주의한다.

- 세션의 사용자는 `ssm-user` 다. docker 는 `sudo docker ...` 로 쓴다.
- 인스턴스가 꺼져 있으면 `TargetNotConnected` 로 실패하고 깨우는 방법을 안내한다.
  `gh workflow run wake-dev.yml` 로 깨우고, 1분쯤 기다렸다가 다시 실행한다.
  막 켜진 직후에는 SSM Agent 가 붙기 전이라 같은 오류가 날 수 있다.
- 이 유저는 인스턴스를 켜고 끄거나 상태를 볼 권한이 없다. 켜고 끄는 건
  `wake-dev` / `hibernate-dev` 워크플로가 한다.

## 외부 접근

외부에서는 `https://dev.scroll-it.site` 로 접근한다. CloudFront 가 TLS 를 끝내고
인스턴스의 private IP 80 번으로 HTTP 요청을 넘긴다. dev 보안그룹은 CloudFront
origin-facing prefix list 에서 오는 인바운드 80 만 허용하므로 인스턴스의 public IP 로는
접근할 수 없다. 자세한 구성은 `infra/dev/README.md` 를 볼 것.

```bash
curl https://dev.scroll-it.site/actuator/health
```

## 수동 실행

```bash
gh workflow run deploy-backend.yml
```

## 아직 안 된 것

- **테스트를 돌리지 않는다.** 이미지 빌드가 `bootJar -x test` 이고
  워크플로우에도 테스트 잡이 없다. `ScrollhaejoApplicationTests` 가 DB 를
  필요로 해서 postgres service 컨테이너를 붙인 별도 잡이 필요하다.
- **ECR 리포지토리를 컴포넌트끼리 공유한다.** `scrolit/dev` 하나에 태그
  프리픽스(`backend-`)로 구분하는데, 라이프사이클 정책이 리포지토리 전체에서
  최근 20 개만 남기므로 프론트엔드가 합류하면 보관 개수를 나눠 쓰게 된다.
  컴포넌트별 리포지토리 분리를 고려할 것.
- **SSM 명령 출력이 2500자에서 잘린다.** 전체 로그가 필요하면 SendCommand 에
  CloudWatch Logs 출력 설정을 붙여야 한다.

## 크롤러 Lambda 자동 배포

`.github/workflows/deploy-crawler.yml`은 `main`에 크롤러 코드, 메시지 스키마, `rss-list/feeds.csv`, 배포 스크립트 또는 워크플로 변경이 push되면 실행된다. `workflow_dispatch`로도 실행할 수 있으며, 다른 브랜치의 수동 실행은 테스트만 하고 배포 잡은 건너뛴다.

1. Python 3.13에서 크롤러와 배포 스크립트 테스트를 실행한다.
2. 기존 시크릿 `AWS_ROLE_ARN`의 역할을 OIDC로 사용한다.
3. 저장소 루트를 컨텍스트로 `summary-pipeline/crawler/Dockerfile`을 빌드한다(`linux/amd64`, `provenance: false`). 결과를 `scrolit/dev/crawler:latest`에 push한다.
4. `scripts/deploy-crawler.sh`가 빌드 결과의 digest로 `scrolit-dev-crawler`를 갱신하고 완료를 기다린다. 실제 이미지·아키텍처·상태가 맞는지 확인한 뒤 `deployed` 태그를 옮긴다.

이 워크플로는 Terraform이나 스케줄을 변경하지 않고 함수를 호출하지도 않는다. 배포 성공은 이미지 갱신 성공을 뜻하며 실제 뉴스 수집은 다음 스케줄이나 별도 수동 호출로 확인한다. 실행 중인 워크플로는 취소하지 않으며, GitHub concurrency는 대기 실행을 최신 실행으로 대체할 수 있으므로 모든 커밋의 배포를 보장하는 큐는 아니다.

최초 사용 전에 `infra/bootstrap/app_deploy_role.tf`의 크롤러 ECR·Lambda 권한 변경을 검토·적용하고, 기존 Lambda·ECR 및 시크릿 `AWS_ROLE_ARN`이 준비되어 있어야 한다. Terraform 적용은 로컬에서 수행한다. 워크플로와 정책을 작성한 것만으로 AWS 권한은 바뀌지 않는다.

배포 스크립트에는 AWS CLI와 `jq`가 필요하다. 필수 환경 변수는 `AWS_REGION`, `ECR_REPOSITORY`, `FUNCTION_NAME`, `IMAGE_URI`이며 `IMAGE_URI`는 태그가 아닌 `@sha256:...` 형식이어야 한다. 원격 변경과 충돌하면 RevisionId 검사로 중단한다. ECR에서 받은 manifest는 바이트를 그대로 보존해 digest가 `IMAGE_URI`와 같은지 확인하고, `deployed` 태그가 붙은 digest도 다시 확인한다. 줄바꿈 하나만 달라져도 다른 manifest에 태그가 붙어 함수 이미지가 정리 대상이 되기 때문이다. 함수 갱신이나 검증에 실패하면 `deployed` 태그를 옮기지 않으며, 태그 이동 실패는 워크플로 실패로 표시한다. 같은 이미지의 재실행에서 `ImageAlreadyExistsException`만 정상으로 취급한다.

실행은 워크플로가 `main`에 반영된 뒤 다음 명령으로도 할 수 있다.

```bash
gh workflow run deploy-crawler.yml --ref main
```
