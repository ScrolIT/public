# bootstrap

계정 단위로 한 번 만들어 두는 리소스. `dev/` 를 destroy해도 남아야 하는 것들이다.

`dev/` 는 이 구성이 만든 호스팅 영역을 조회하므로, 이 구성을 먼저 apply한다.
**로컬에서 관리자 권한 자격증명으로 직접 apply** 한다.

## 구성 리소스

| 리소스 | 내용 |
| --- | --- |
| OIDC provider | `token.actions.githubusercontent.com`, audience `sts.amazonaws.com` (기존 것을 조회, `var.create_oidc_provider`) |
| IAM Role | `scrolit-github-actions-app-deploy` — 이 리포지토리(`ScrolIT/private`)의 워크플로가 assume |
| IAM Policy | 앱 배포용 ECR push + SSM SendCommand 정책 |
| IAM Role | `scrolit-github-actions-dev-instance-power` — 같은 리포지토리가 assume, dev 인스턴스 stop/start와 상태 조회 |
| ECR | `scrolit/dev` 리포지토리, push 시 스캔, AES256 암호화, 라이프사이클 정책 |
| ECR | `scrolit/dev/crawler` 리포지토리 — 크롤러 Lambda 이미지. 설정은 위와 같고, 라이프사이클 정책은 따로(태그 없는 이미지만 개수로 정리). Lambda가 pull할 수 있게 리포지토리 정책을 둔다 |
| Route 53 | `scroll-it.site` 퍼블릭 호스팅 영역 (`var.domain_name`) |
| Cost allocation tag | `project`, `stage` 태그 키를 비용 할당 태그로 활성화 (계정 전체 설정, 소급 적용 안 됨) |
| Budgets | `<project>-daily-cost` — `project` 태그가 붙은 리소스의 일별 비용 한도(기본 5 USD), 50%·100% 초과 시 이메일 알림만 보냄 (`var.budget_alert_emails`) |

thumbprint는 AWS가 자체 검증하므로 관리하지 않는다.

## 사용법

```bash
cd bootstrap

# ../backend.hcl 이 없으면 ../backend.hcl.example 을 복사해 계정 ID를 채운다.
terraform init -backend-config=../backend.hcl
terraform apply
```

state는 `dev/` 와 같은 버킷의 `bootstrap/terraform.tfstate` 키에 저장된다.
버킷은 사전에 수동으로 만들어져 있어야 하며 이 구성이 관리하지 않는다.

## 앱 배포 역할 (`scrolit-github-actions-app-deploy`)

이 리포지토리(`ScrolIT/private`)의 GitHub Actions 워크플로가 OIDC로 assume하는
역할. 인프라를 만드는 권한은 없다. 역할 ARN은 리포지토리 시크릿 `AWS_ROLE_ARN`에 넣는다.

```bash
terraform output app_deploy_role_arn
```

### 누가 assume할 수 있나

```
repo:ScrolIT@323919827/private@1260239833:ref:refs/heads/main
```

`var.app_github_subject_patterns`로 조정한다.

이름 뒤에 붙은 숫자는 GitHub의 **immutable subject** 형식으로, 조직 ID와
리포지토리 ID다. 이름은 바뀌거나 재사용될 수 있지만 ID는 불변이라, 리포를
지웠다 같은 이름으로 다시 만들어 신뢰를 가로채는 경로가 막힌다. 2026-07-15
이후 생성된 리포지토리의 기본값이며 끌 수 없다. ID는 `var.github_owner_id`,
`var.app_github_repo_id`로 관리하고, 비워두면 예전 이름 기반 형식으로 돌아간다.

```bash
gh api orgs/ScrolIT --jq .id
gh api repos/ScrolIT/private --jq .id
```

**"PR approve 시"는 이 trust policy로 표현할 수 없다.** GitHub OIDC 토큰의
`sub` 클레임에는 ref / pull_request / environment / workflow만 담기고 리뷰
승인 여부는 들어있지 않다. `...:pull_request`로 열면 승인
여부와 무관하게 모든 PR 워크플로우가 assume할 수 있게 된다.

승인을 실제로 강제하려면 GitHub Environment에 required reviewers를 걸고
그 environment를 sub에 넣는다. 승인 전에는 job 자체가 대기하므로 토큰이
발급되지 않는다.

```hcl
app_github_subject_patterns = [
  "ref:refs/heads/main",
  "environment:deploy",
]
```

현재 기본값은 `main` 브랜치 실행, 즉 **머지 이후 push에서만** 동작한다.

### 권한 범위

| 대상 | 범위 |
| --- | --- |
| ECR | `ecr:GetAuthorizationToken` — 리소스 제한 불가라 `*` |
| ECR | `scrolit/dev`, `scrolit/dev/crawler` 리포지토리에 한해 레이어 업로드 / `PutImage` / 읽기 |
| Lambda | `scrolit-dev-crawler`, `scrolit-dev-news-store` 함수의 `UpdateFunctionCode`, `GetFunction`, `GetFunctionConfiguration` |
| SSM | `ssm:SendCommand` — `project=scrolit`, `stage=dev` 태그가 달린 EC2 인스턴스만 |
| SSM | `ssm:SendCommand` — `AWS-RunShellScript` 문서만 (`var.app_ssm_documents`) |
| SSM | `ssm:GetParameter` — `/scrolit/dev/instance-id` 파라미터만 |
| SSM | 명령 결과 폴링(`GetCommandInvocation` 등) — 리소스 제한 불가라 `*` |

대상 인스턴스를 ID가 아니라 태그로 좁힌 이유는 인스턴스가 재생성되어 ID가
바뀌어도 정책이 그대로 유효하기 때문이다. `dev/`의 인스턴스는 provider
`default_tags`로 `project`/`stage` 태그를 달고 있다.

ECR 리포지토리는 같은 구성 안에 있으므로(`ecr.tf`) 정책이 그 ARN을
`aws_ecr_repository.dev.arn`, `aws_ecr_repository.crawler.arn`으로 직접 참조한다. Lambda 권한은
`local.crawler_function_arn`과 `local.news_store_function_arn`이 가리키는 각 함수에 한정한다.
저장 Lambda의 첫 자동 배포 전에 이 구성에서 `terraform apply`로 앱 배포 역할의 권한을 반영한다.

## 인스턴스 전원 역할 (`scrolit-github-actions-dev-instance-power`)

앱 배포 역할과 **같은 trust policy**(같은 리포지토리, 같은 `sub`, 같은 `aud`)를
그대로 쓰는 역할. 앱 배포 역할의 trust policy 문서를 직접 참조하므로
`var.app_github_subject_patterns`를 바꾸면 두 역할에 함께 반영된다.

역할 ARN은 리포지토리 시크릿 `AWS_INSTANCE_POWER_ROLE_ARN`에 넣는다.

```bash
terraform output dev_instance_power_role_arn
```

| 대상 | 범위 |
| --- | --- |
| EC2 | `ec2:StopInstances`, `ec2:StartInstances` — `project=scrolit`, `stage=dev` 태그가 달린 인스턴스만 |
| EC2 | `ec2:DescribeInstances` — 리소스 제한 불가라 `*` |
| SSM | `ssm:GetParameter` — `/scrolit/dev/instance-id` 파라미터만 |

`dev/`의 `news_store.tf`가 이 역할에 인라인 정책을 하나 더 붙인다. 요약 결과 저장 Lambda의 이벤트 소스 매핑 하나에 `lambda:UpdateEventSourceMapping`과 `lambda:GetEventSourceMapping`(깨우기·재우기 워크플로가 매핑이 `Enabled`·`Disabled`가 될 때까지 상태를 확인한다), 그 UUID를 담은 `/scrolit/dev/news-store-mapping-uuid`에 `ssm:GetParameter`다. 매핑 ARN을 아는 쪽이 `dev/`라서 그쪽에서 붙이며, 이 역할이 다시 만들어지면 `dev/`도 다시 apply해야 한다.

`StopInstances`에는 최대 절전(`--hibernate`) 정지도 포함된다.
`StopInstances`와 `StartInstances`는 상태 전환을 시작만 하고 바로 응답하므로,
워크플로(`wake-dev.yml`, `hibernate-dev.yml`)는 `DescribeInstances`로 3초마다
상태를 조회해 전환이 끝날 때까지 기다린다. 이 권한은 읽기 전용이지만
`*`라서 계정 안 모든 인스턴스의 정보를 볼 수 있다.

앱 배포 역할의 SSM 권한과 같은 이유로 인스턴스 ID가 아니라 태그로 좁혔다.
`dev/`가 인스턴스를 교체해 ID가 바뀌어도 다시 apply할 필요가 없고,
인스턴스가 없을 때도 이 구성을 apply할 수 있다.

## ECR 리포지토리

컨테이너 이미지 리포지토리 이름은 `<project>/<stage>` 즉 `scrolit/dev`다.
`dev/` 가 아니라 여기에 두는 이유는 두 가지다. 앱 배포 역할의 정책이 이
리포지토리 ARN을 참조하고, `dev/` 를 destroy해도 이미지는 남아야 한다.

| 설정 | 값 |
| --- | --- |
| 태그 변경 | `MUTABLE` (`var.ecr_image_tag_mutability`) |
| push 시 취약점 스캔 | 활성화 |
| 암호화 | `AES256` |
| `force_delete` | `false` (`var.ecr_force_delete`) — 이미지가 남아 있으면 `destroy` 실패 |

라이프사이클 정책 두 가지가 적용된다.

1. 태그 없는 이미지는 7일 후 만료 (`var.ecr_untagged_expiry_days`)
2. 최근 20개 이미지만 보관 (`var.ecr_max_image_count`)

push는 레지스트리에 docker 로그인한 뒤 수행한다.
전체 명령은 `terraform output ecr_login_command`로 확인할 수 있다.

```bash
aws ecr get-login-password --region ap-northeast-2 \
  | docker login --username AWS --password-stdin <account-id>.dkr.ecr.ap-northeast-2.amazonaws.com

docker build -t "$(terraform output -raw ecr_repository_url):latest" .
docker push "$(terraform output -raw ecr_repository_url):latest"
```

인스턴스에서 pull하는 방법은 [dev/README.md](../dev/README.md)를 참고한다.

### 크롤러 리포지토리

크롤러 Lambda(`dev/crawler.tf`)의 이미지는 `scrolit/dev/crawler`에 둔다. 태그 변경,
스캔, 암호화, `force_delete` 설정은 위 리포지토리와 같다. 태그는 `latest`와 `deployed`가
옮겨 다니므로 `MUTABLE`이어야 한다.

**라이프사이클 정책은 위 리포지토리와 다르다.** EC2 컨테이너는 한 번 pull한 이미지로 계속
돌지만, Lambda는 ECR에서 이미지를 주기적으로 다시 가져오고, 이미지가 없으면 함수가
`Failed`가 되어 모든 호출이 실패한다. 몇 주 호출이 없어 `Inactive`가 된 함수를 다시
깨울 때도 이미지가 필요하다([AWS 문서](https://docs.aws.amazon.com/lambda/latest/dg/images-create.html#images-lifecycle)).
함수는 마지막으로 갱신할 때의 digest를 쥐고 있어서, 새 `latest`를 push하면 함수가 쓰는
이미지는 태그 없는 이미지가 된다. 그래서 위 리포지토리처럼 태그 없는 이미지를 7일 뒤에
지우면, 함수 갱신을 빠뜨렸거나 함수를 몇 주 쓰지 않은 사이에 함수의 이미지가 사라질 수 있다.

| 규칙 | 값 |
| --- | --- |
| 태그 없는 이미지 | 최근 3개만 남긴다(`var.crawler_ecr_untagged_keep_count`). 기간으로는 지우지 않는다 |
| 태그 있는 이미지 | 지우지 않는다. 쓰는 태그는 `latest`와 `deployed` 둘뿐이라 많아야 2개다 |

함수를 갱신한 뒤에는 함수가 쓰는 이미지에 `deployed` 태그를 옮긴다([dev/README.md](../dev/README.md#크롤러-lambda)의
배포 순서). 그러면 함수의 이미지에는 항상 태그가 있어 어떤 규칙으로도 지워지지 않는다.
태그를 옮기지 못했어도 태그 없는 이미지 3개까지는 남으므로 push 몇 번만큼 여유가 있다.

- **`dev/`를 apply하기 전에 `latest` 태그 이미지를 한 번 push해야 한다.** apply한 뒤에는
  `deployed` 태그를 붙인다([dev/README.md](../dev/README.md#크롤러-lambda)). Lambda 함수는
  Lambda 함수는 이미 있는 이미지로만 만들 수 있다. 빌드 방법은
  [summary-pipeline/crawler/LAMBDA.md](../../summary-pipeline/crawler/LAMBDA.md)에 있다.
- Lambda는 함수의 실행 역할이 아니라 서비스 자신의 권한으로 이미지를 pull하므로,
  리포지토리 정책이 `lambda.amazonaws.com`에 `BatchGetImage`, `GetDownloadUrlForLayer`를
  허용한다. `aws:sourceArn`으로 함수 `scrolit-dev-crawler` 하나로 좁혔다. 함수 이름은
  `dev/crawler.tf`와 맞춰 `local.crawler_function_arn`에서 만든다.
- 앱 배포 역할의 크롤러 저장소 push와 Lambda 갱신 권한을 `app_deploy_role.tf`에 정의했다. 변경한 정책을 먼저 로컬에서 적용해야 `.github/workflows/deploy-crawler.yml`을 사용할 수 있다. 워크플로는 `latest`를 push하고 빌드 digest로 함수를 갱신한 뒤 `deployed`를 옮긴다. 태그가 계속 쌓이지 않도록 커밋별 태그는 만들지 않는다.

```bash
aws ecr get-login-password --region ap-northeast-2 \
  | docker login --username AWS --password-stdin <account-id>.dkr.ecr.ap-northeast-2.amazonaws.com

# 레포 루트에서
docker build --platform linux/amd64 --provenance=false -f summary-pipeline/crawler/Dockerfile \
  -t "$(terraform -chdir=infra/bootstrap output -raw crawler_ecr_repository_url):latest" .
docker push "$(terraform -chdir=infra/bootstrap output -raw crawler_ecr_repository_url):latest"
```

## Route 53 호스팅 영역

도메인 `scroll-it.site`는 gabia에서 등록했고, DNS는 이 구성이 만드는 Route 53
호스팅 영역이 맡는다. `dev/` 는 이름으로 영역을 조회해 레코드(ACM 검증 레코드,
`dev.scroll-it.site` Alias)만 추가한다.

영역을 `dev/` 가 아니라 여기에 두는 이유는 네임서버 때문이다. 영역을 새로 만들 때마다
네임서버 4개가 새로 배정되고 gabia에 손으로 다시 입력해야 한다. 여기에 두면
`dev/` 를 destroy하고 다시 만들어도 위임은 그대로다.

처음 apply한 뒤 한 번만 아래를 진행한다.

1. 네임서버 4개를 확인한다.

   ```bash
   terraform output name_servers
   ```

2. gabia 도메인 관리 → 네임서버 설정에서 기존 값을 지우고 위 4개를 1~4차에 입력한다.
   끝의 `.`은 빼고 넣는다.
3. 위임이 반영됐는지 확인한다. 전파에는 수 분에서 길게는 48시간까지 걸린다.

   ```bash
   dig NS scroll-it.site +short   # awsdns 4개가 나와야 한다
   ```

**위임이 끝나기 전에 `dev/` 를 apply하지 않는다.** `dev/` 의 ACM 인증서는 이
영역의 DNS 레코드로 검증되는데, 위임 전에는 ACM이 레코드를 찾지 못해
`aws_acm_certificate_validation`이 타임아웃까지 기다리다 apply가 실패한다.

영역을 destroy하면 네임서버가 바뀌므로, 다시 만들었다면 gabia 설정도 다시 해야 한다.

## 이미 OIDC provider가 있는 경우

계정당 URL별로 provider는 하나만 존재할 수 있다. 이미 만들어져 있다면
apply가 `EntityAlreadyExists` 로 실패하므로, 새로 만드는 대신 기존 것을
조회하도록 바꾼다.

```hcl
create_oidc_provider = false
```
