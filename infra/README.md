# infra

ScrolIT 인프라 Terraform 구성. 앱 리포지토리(`ScrolIT/private`)의 `infra/` 디렉터리에
있으며, 보관(archive)된 `ScrolIT/infra` 리포지토리에서 옮겨 왔다.

| 디렉터리 | 내용 |
| --- | --- |
| `bootstrap/` | 앱 배포용 IAM 역할 + ECR 리포지토리 + Route 53 호스팅 영역 — [bootstrap/README.md](bootstrap/README.md) |
| `dev/` | 개발 서버 구성 (VPC, EC2, CloudFront 등) — [dev/README.md](dev/README.md) |

두 Terraform 구성은 state 버킷은 공유하고 key만 나눈다. 둘 다 로컬에서
관리자 자격증명으로 apply한다. `infra/**`가 바뀐 PR에서는
[GitHub Actions](../.github/workflows/test-summary-pipeline.yml)가 포맷을 검사하고,
두 구성을 `terraform init -backend=false`와 `terraform validate`로 검증한다.

| 구성 | state key | 실행 주체 |
| --- | --- | --- |
| `bootstrap/` | `bootstrap/terraform.tfstate` | 로컬, 관리자 자격증명 |
| `dev/` | `dev/terraform.tfstate` | 로컬, 관리자 자격증명 |

## 처음 설정하는 순서

1. **state 버킷 준비** — `scrolit-tfstate-bucket-<account-id>-ap-northeast-2-an`.
   Terraform이 관리하지 않으므로 수동으로 만들어져 있어야 한다.
   버킷 이름은 `infra/backend.hcl`에 적는다. 이름에 계정 ID가 들어가므로 Git이
   무시하는 파일이다. `cp backend.hcl.example backend.hcl` 후 `<account-id>`를 채운다.
2. **`bootstrap/` apply** — 자세한 내용은 [bootstrap/README.md](bootstrap/README.md).
3. **`dev/` apply** — 자세한 내용은 [dev/README.md](dev/README.md).
