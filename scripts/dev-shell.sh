#!/usr/bin/env bash
# dev 인스턴스에 SSM Session Manager 셸을 연다. 팀원이 로컬에서 실행한다.
#
#   scripts/dev-shell.sh                        # 셸 열기
#   scripts/dev-shell.sh --setup operator-key.txt   # 최초 1회: 받은 키를 프로파일로 등록
#   age -d -i ~/.ssh/id_ed25519 operator-key.age | scripts/dev-shell.sh --setup
#
# 키는 infra/dev/create-operator-access-key.sh 가 발급한 scrolit-dev-operator
# 유저의 것이다. 이 유저는 인스턴스 ID 조회와 세션 열기만 할 수 있고,
# 인스턴스를 켜고 끄는 건 wake-dev / hibernate-dev 워크플로가 한다.
# macOS 기본 bash(3.2)에서도 돌아야 한다. Windows 는 같은 동작의
# dev-shell.ps1 을 PowerShell 에서 쓴다.
set -euo pipefail

PROFILE="${DEV_SHELL_PROFILE:-scrolit-dev}"
REGION=ap-northeast-2
INSTANCE_ID_PARAMETER=/scrolit/dev/instance-id

die() {
  echo "error: $*" >&2
  exit 1
}

command -v aws >/dev/null || die "AWS CLI v2 is required. macOS: brew install awscli"

# create-operator-access-key.sh 의 출력(credentials 형식)에서 두 값만 뽑아
# 프로파일로 등록한다. 파일을 주지 않으면 stdin 에서 읽는다.
setup() {
  local input key_id secret
  input=$(tr -d '\r' <"${1:-/dev/stdin}")
  key_id=$(awk -F' *= *' '$1 == "aws_access_key_id" { print $2 }' <<<"$input")
  secret=$(awk -F' *= *' '$1 == "aws_secret_access_key" { print $2 }' <<<"$input")
  [ -n "$key_id" ] && [ -n "$secret" ] \
    || die "aws_access_key_id and aws_secret_access_key not found in the input."

  aws configure set aws_access_key_id "$key_id" --profile "$PROFILE"
  aws configure set aws_secret_access_key "$secret" --profile "$PROFILE"
  aws configure set region "$REGION" --profile "$PROFILE"

  # 키가 살아 있는지 바로 확인한다. sts 는 IAM 권한 없이도 호출된다.
  aws sts get-caller-identity --profile "$PROFILE" --query Arn --output text >/dev/null \
    || die "profile ${PROFILE} was saved, but AWS rejected the key."
  echo "Saved profile ${PROFILE}. Run $0 to open a shell." >&2
}

if [ "${1:-}" = "--setup" ]; then
  setup "${2:-}"
  exit 0
fi

command -v session-manager-plugin >/dev/null || die "the Session Manager plugin is required.
  macOS: brew install --cask session-manager-plugin
  other: https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html"

aws configure list-profiles | grep -qx "$PROFILE" \
  || die "profile ${PROFILE} not found. Register the key you received first: $0 --setup <key file>"

export AWS_PROFILE="$PROFILE" AWS_REGION="$REGION"

# 인스턴스가 교체되면 ID 가 바뀌므로 매번 파라미터에서 읽는다.
instance_id=$(aws ssm get-parameter --name "$INSTANCE_ID_PARAMETER" \
  --query Parameter.Value --output text) \
  || die "could not read ${INSTANCE_ID_PARAMETER}. Check the key: aws sts get-caller-identity --profile ${PROFILE}"

# stderr 를 따로 받아 두었다가 실패 원인을 보고 안내한다. 세션 화면은
# stdout 과 터미널로 오가므로 영향이 없다.
err=$(mktemp)
trap 'rm -f "$err"' EXIT

echo "Connecting to ${instance_id} as ssm-user (use sudo for docker)." >&2
set +e
aws ssm start-session --target "$instance_id" 2>"$err"
status=$?
set -e
cat "$err" >&2

# 꺼져 있거나 막 켜져 SSM Agent 가 아직 붙지 않은 경우다. 이 유저에게는
# 인스턴스 상태를 볼 권한이 없어서 오류 코드로 판단한다.
if grep -q TargetNotConnected "$err"; then
  cat >&2 <<EOF

The instance is stopped, or still starting. Wake it, wait a minute, and run this again:
  gh workflow run wake-dev.yml
  (or GitHub > Actions > Wake dev instance > Run workflow)
EOF
fi
exit "$status"
