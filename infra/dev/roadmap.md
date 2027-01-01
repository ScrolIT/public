# dev 서버 로드맵

dev 서버(`scrolit-dev`) 운영 작업의 진행 상황을 관리한다. 항목을 끝내면 체크하고 날짜를 적는다.
방향이 바뀌면 지우지 말고 취소선과 사유를 남긴다.

## 컨테이너 로그

`scrollhaejo-backend`, `scrollhaejo-db`의 stdout, stderr는 Docker의 `awslogs` 로그 드라이버가
CloudWatch Logs 그룹 `/scrolit/dev/app`(보존 14일)으로 보낸다. 그룹과 권한은 `logs.tf`,
드라이버 설정은 리포지토리 루트의 `docker-compose.dev.yml`에 있다. 자세한 내용은
[README.md](README.md#컨테이너-로그)에 있다.

지금은 dev 계정에 접근할 수 있는 사람만 로그를 볼 수 있다. 다른 계정이나 AWS 계정이 없는 사람도
보게 하려고, 먼저 CloudWatch 대시보드 공유를 쓰고 나중에 CloudWatch cross-account
observability(OAM)를 도입한다.

| 방법 | 보는 사람 | 로그 복사 | 단계 |
| --- | --- | --- | --- |
| 대시보드 공유 | 공유받은 사람 (AWS 계정 불필요) | 없음 | 먼저 |
| OAM | 모니터링 계정의 사용자. 자기 계정 콘솔에서 Logs Insights로 직접 조회 | 없음 | 나중 |

### 1. CloudWatch Logs 전송

- [x] 로그 그룹과 인스턴스 역할의 쓰기 권한 Terraform 작성 (`logs.tf`), `terraform apply` (2026-10-28)
- [x] `docker-compose.dev.yml`에 awslogs 드라이버 설정, 배포 워크플로와 `dev-backend.sh`가 함께 넘기도록 수정 (2026-10-28)
- [x] 배포 후 CloudWatch에 backend, db 로그가 들어오는지 확인 (`aws logs tail /scrolit/dev/app --follow`) (GitHub 이슈 #28, 2026-11-11)
- [ ] ~~SQL debug 로그 양을 Logs Insights로 재 보고 서버에서 끌지 다시 정하기~~ 양을 재지 않고, 개발 서버이므로 켜 두기로 함. 운영 전환 때의 재검토는 GitHub 이슈 #49 (2026-11-23)

### 2. 대시보드 공유 (먼저)

- [x] 콘솔에서 시험 대시보드 `scrolit-test` 만들기: Spring, Postgres 로그 표를 스트림 이름 접두사로 나눔 (2026-10-28)
- [x] 공유 방식 정하기: 지정한 이메일 (2026-10-28)
- [x] 공유 시 AWS가 함께 만드는 리소스 확인: Cognito identity pool(`us-east-1`), IAM 역할 `/service-role/CWDBSharing-ReadOnlyAccess-...`. README에 기록 (2026-10-29)
- [x] 공유받은 쪽의 로그 위젯 권한 오류 확인. 공유 역할의 기본 정책에 로그 권한이 없어서, 로그 그룹으로 좁힌 인라인 정책을 콘솔에서 추가 (2026-10-28)
- [x] 대시보드와 공유 역할의 로그 권한을 Terraform으로 작성 (`dashboard.tf`, 2026-10-29)
- [x] `terraform apply`로 `scrolit-dev-app-logs` 만들기 (2026-10-29)
- [x] 새 대시보드를 지정한 이메일로 공유. 새 역할 `CWDBSharing-ReadOnlyAccess-FAAXY9RC`가 생겨 `app_log_dashboard_sharing_role_name`에 적음 (2026-10-29)
- [x] 시험 대시보드 `scrolit-test` 삭제 (2026-10-29)
- [x] 역할 이름을 적은 뒤 다시 `apply`해 공유 역할에 로그 권한 붙이기 (2026-10-29)
- [x] 시크릿 창에서 공유 링크로 로그 표가 보이는지 확인 (2026-10-29)
- [x] `scrolit-test` 공유에 쓰인 역할 `CWDBSharing-ReadOnlyAccess-OGN32P6L` 정리: 인라인 정책 삭제, 관리형 정책 분리와 삭제, 역할 삭제. 이 역할을 가리키는 user pool 그룹은 대시보드와 함께 이미 지워졌다. Cognito pool은 함께 쓰므로 남겼다 (2026-10-29)
- [x] 표 개선: 로그 줄 앞의 시각을 버리고 `level`, `app`을 열로 뺌. Spring `ERROR`만 보는 위젯 추가, 높이 비율 Spring 1/2, 에러 1/4, Postgres 1/4 (2026-10-29)
- [ ] 팀원 이메일을 공유 대상에 추가

### 3. OAM 도입 (나중)

- [ ] 로그를 볼 모니터링 계정 정하기
- [ ] 모니터링 계정에 sink와 sink policy 만들기 (dev 계정의 link만 허용). 이 리소스는 다른 계정에 있으므로 이 저장소의 `dev/` 구성으로는 apply할 수 없다. 관리 위치를 정한다
- [ ] dev 계정에 link 만들기 (`aws_oam_link`, 공유 대상 `AWS::Logs::LogGroup`). sink와 같은 리전(`ap-northeast-2`)이어야 한다
- [ ] 모니터링 계정 콘솔에서 Logs Insights로 `/scrolit/dev/app` 조회 확인
- [ ] OAM 도입 후 대시보드 공유를 유지할지 정하기

## 결정 기록

| 날짜 | 결정 | 근거 |
| --- | --- | --- |
| 2026-10-28 | 컨테이너 로그는 CloudWatch agent가 아니라 awslogs 드라이버로 보낸다 | json-file 파일 회전, Docker JSON으로 감싼 줄, 컨테이너 ID로 된 스트림 이름을 따로 처리하지 않아도 된다 |
| 2026-10-28 | 로그 그룹은 Terraform이 만들고, 역할에 `logs:CreateLogGroup`을 주지 않는다 | 드라이버가 만든 그룹은 보존 기간이 무기한이고 `default_tags`가 붙지 않아 비용 예산에서 빠진다 |
| 2026-10-28 | awslogs는 `mode: non-blocking` | CloudWatch 전송이 막혀도 API 요청 처리가 멈추지 않게 한다. 대신 버퍼가 차면 로그 일부를 버린다 |
| 2026-10-28 | 서버에서도 `org.hibernate.SQL: debug`를 당분간 켜 둔다 | ~~지금 Hibernate로 쿼리하는 곳이 `/api/health/db`뿐이라 로그 양이 적다~~ `/api/v1/**`도 Hibernate로 쿼리하게 되어 2026-11-23 결정으로 대체 |
| 2026-10-28 | 다른 계정과의 로그 공유는 대시보드 공유를 먼저, OAM을 나중에 | 둘 다 로그를 복사하지 않는다. 대시보드 공유는 AWS 계정이 없는 사람도 볼 수 있고, OAM은 로그를 볼 모니터링 계정이 정해져야 한다 |
| 2026-10-28 | Logs centralization과 구독 필터는 쓰지 않는다 | centralization은 AWS Organizations가 필요하다. 로그를 실시간으로 외부에 보낼 필요도 아직 없다 |
| 2026-10-28 | 대시보드는 지정한 이메일로 공유한다 | 공개 링크는 링크를 아는 누구나 로그 원문을 볼 수 있다. SSO는 IdP를 따로 구성해야 한다 |
| 2026-10-29 | 대시보드는 Terraform으로, 공유는 콘솔에서 한다 | 대시보드 공유에는 API가 없다. 대시보드 내용은 리뷰하고 다시 만들 수 있게 코드로 둔다 |
| 2026-10-29 | 공유 역할의 로그 권한은 Terraform이 역할 이름을 변수로 받아 붙인다 | 역할은 콘솔이 만들지만, 로그 그룹 범위로 좁힌 권한을 수동 입력 없이 리뷰할 수 있게 한다 |
| 2026-10-29 | 대시보드 이름은 `scrolit-dev-app-logs`로 새로 만들고 다시 공유한다 | `scrolit-test`를 import하면 다시 공유하지 않아도 되지만 시험용 이름이 남는다 |
| 2026-11-23 | dev 서버에서는 `org.hibernate.SQL: debug`를 계속 켜 둔다 | 개발 서버이므로 허용한다(GitHub 이슈 #28). 운영 환경으로 옮길 때 다시 정한다(GitHub 이슈 #49) |
| 2026-12-29 | SQL debug 로그 기본값을 `info`(`format_sql: false`)로 바꾸고 `dev` 프로필(`application-dev.yml`)에서만 켠다 | 운영 배포 시 프로필을 빠뜨려도 SQL debug 로그가 켜지지 않게 한다(GitHub 이슈 #49). `docker-compose.dev.yml`에 `SPRING_PROFILES_ACTIVE=dev`를 지정한다 |
