#!/usr/bin/env bash
# 이미 떠 있는 dev 인스턴스에 Docker Compose v2 플러그인을 설치한다.
# SSM SendCommand(AWS-RunShellScript)로 root 권한에서 실행된다.
# 실행 방법은 README.md 의 "Compose 플러그인 설치" 절을 볼 것.
#
# 인스턴스를 새로 만들 때는 infra/dev/user_data.sh 가 같은 일을 한다.
# 한쪽만 고치면 신규 인스턴스와 기존 인스턴스가 갈라지므로 함께 고칠 것.
#
# 멱등하다. 이미 설치돼 있으면 아무것도 하지 않는다.
set -euo pipefail

# 태그(v2.x.y)를 넣으면 그 버전으로 고정된다.
COMPOSE_VERSION="${COMPOSE_VERSION:-latest}"
PLUGIN_DIR=/usr/local/lib/docker/cli-plugins

if docker compose version >/dev/null 2>&1; then
  echo "already installed: $(docker compose version --short)"
  exit 0
fi

# AL2023 리포지토리에는 compose 플러그인 패키지가 없다.
#   $ dnf install -y docker-compose-plugin
#   No match for argument: docker-compose-plugin
# 그래서 dnf 를 거치지 않고 릴리스 바이너리를 직접 받는다.
if [ "$COMPOSE_VERSION" = latest ]; then
  url="https://github.com/docker/compose/releases/latest/download/docker-compose-linux-$(uname -m)"
else
  url="https://github.com/docker/compose/releases/download/${COMPOSE_VERSION}/docker-compose-linux-$(uname -m)"
fi
install -d -m 0755 "$PLUGIN_DIR"
tmp="$(mktemp)"
curl -fsSL -o "$tmp" "$url"
install -m 0755 "$tmp" "$PLUGIN_DIR/docker-compose"
rm -f "$tmp"

docker compose version
