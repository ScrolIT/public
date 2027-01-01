#!/usr/bin/env bash
# dev EC2 인스턴스 위에서 SSM SendCommand 로 실행된다(root).
# 워크플로우가 이 스크립트 앞줄에서 IMAGE / REGION / COMPOSE_B64 / COMPOSE_DEV_B64 를 export 한다.
# COMPOSE_B64 는 리포지토리 루트의 docker-compose.yml 을 base64 로 인코딩한 값이다.
# 로컬 개발과 같은 파일을 쓰고, 서버에만 필요한 값은 아래에서 export 해 덮어쓴다.
# COMPOSE_DEV_B64 는 docker-compose.dev.yml 이다. 변수로 바꿀 수 없는 서버 전용 설정
# (로그 드라이버 등)을 담고, docker-compose.yml 위에 겹쳐 쓴다.
#
# 인스턴스에 compose 플러그인이 있어야 한다. 신규 인스턴스는
# infra/dev/user_data.sh 가, 기존 인스턴스는 scripts/install-compose.sh 가 설치한다.
set -euo pipefail

: "${IMAGE:?IMAGE is not set}"
: "${COMPOSE_B64:?COMPOSE_B64 is not set}"
: "${COMPOSE_DEV_B64:?COMPOSE_DEV_B64 is not set}"
REGION="${REGION:-ap-northeast-2}"

APP_DIR=/opt/scrollhaejo
ENV_FILE="$APP_DIR/.env"
COMPOSE_FILE="$APP_DIR/docker-compose.yml"
COMPOSE_DEV_FILE="$APP_DIR/docker-compose.dev.yml"
DB_CONTAINER=scrollhaejo-db
APP_CONTAINER=scrollhaejo-backend

# docker-compose.yml 의 서버용 값. shell 환경변수가 .env 보다 우선한다.
export BACKEND_IMAGE="$IMAGE"
export RESTART_POLICY=unless-stopped
# docker run 시절부터 쓰던 볼륨. 바꾸면 빈 DB 가 뜬다.
export POSTGRES_VOLUME=scrollhaejo-postgres-data
# 보안그룹이 막고 있지만 호스트 밖으로는 아예 열지 않는다.
export POSTGRES_PORT=127.0.0.1:5432
# 호스트 80 번을 컨테이너 8080 에 연결한다. 컨테이너 안의 포트는 그대로다.
export SERVER_PORT=80
# 내부 저장 API 공유 토큰을 담은 SSM 파라미터(infra/dev/news_store.tf). 값이 아니라 이름만 넘기고,
# 백엔드가 인스턴스 역할로 읽어 주기적으로 다시 읽는다. 토큰 값은 서버 디스크에 남지 않는다.
export INTERNAL_API_TOKEN_PARAMETER=/scrolit/dev/internal-api-token
export AWS_REGION="$REGION"
# 기사 임베딩 백필용 OpenRouter API 키 SSM 파라미터(infra/dev/summarizer.tf).
export EMBEDDING_API_KEY_PARAMETER=/scrolit/dev/openrouter-api-key
export EMBEDDING_BASE_URL=https://openrouter.ai/api/v1
export EMBEDDING_MODEL=openai/text-embedding-3-small

if ! docker compose version >/dev/null 2>&1; then
  echo "docker compose plugin is missing. Run scripts/install-compose.sh first." >&2
  exit 1
fi

echo "=== login to ECR ==="
registry="${IMAGE%%/*}"
aws ecr get-login-password --region "$REGION" \
  | docker login --username AWS --password-stdin "$registry"

# DB 비밀번호는 인스턴스에만 둔다. GitHub 시크릿에도, SSM 명령 이력에도 남지 않는다.
# 첫 배포에서 한 번 만들고 이후 배포는 같은 값을 재사용한다.
# compose 는 compose 파일과 같은 디렉터리의 .env 를 자동으로 읽는다.
mkdir -p "$APP_DIR"
if [ ! -f "$ENV_FILE" ]; then
  echo "=== generating $ENV_FILE ==="
  (umask 077; printf 'POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 24)" > "$ENV_FILE")
fi

printf '%s' "$COMPOSE_B64" | base64 -d > "$COMPOSE_FILE"
printf '%s' "$COMPOSE_DEV_B64" | base64 -d > "$COMPOSE_DEV_FILE"
compose() { docker compose -f "$COMPOSE_FILE" -f "$COMPOSE_DEV_FILE" "$@"; }

# docker run 으로 배포하던 시절의 컨테이너는 이 compose 프로젝트 소속이 아니라서
# 이름이 겹쳐 up 이 실패한다. 한 번 지우고 compose 로 다시 만든다.
# DB 데이터는 볼륨에 있으므로 컨테이너를 지워도 남는다.
for container in "$DB_CONTAINER" "$APP_CONTAINER"; do
  docker inspect "$container" >/dev/null 2>&1 || continue

  owner=$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$container")
  [ "$owner" = "$APP_DIR" ] && continue

  # 다른 볼륨을 쓰는 DB 를 지우면 compose 가 빈 볼륨으로 새 DB 를 띄운다.
  # 데이터가 사라진 것처럼 보이므로 사람이 확인하도록 멈춘다.
  if [ "$container" = "$DB_CONTAINER" ]; then
    mounted=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}' "$container")
    if [ "$mounted" != "$POSTGRES_VOLUME" ]; then
      echo "$DB_CONTAINER uses volume '$mounted', expected '$POSTGRES_VOLUME'. Migrate the data by hand." >&2
      exit 1
    fi
  fi

  echo "=== removing $container created outside compose ==="
  docker rm -f "$container" >/dev/null
done

echo "=== pull $IMAGE ==="
compose pull --quiet

# 서버에는 backend 소스가 없으므로 build 를 막고 방금 받은 이미지로만 띄운다.
# db 가 healthy 가 될 때까지 backend 기동을 미룬다(depends_on).
# 이미지가 바뀐 backend 만 다시 만들고, 설정이 그대로인 db 는 건드리지 않는다.
echo "=== compose up ==="
compose up -d --no-build --remove-orphans

echo "=== health check ==="
for _ in $(seq 1 60); do
  if curl -fsS http://localhost:$SERVER_PORT/actuator/health 2>/dev/null | grep -q '"status":"UP"'; then
    echo "backend is UP"
    docker image prune -f >/dev/null 2>&1 || true
    exit 0
  fi
  sleep 5
done

echo "backend did not become healthy within 5 minutes" >&2
compose logs --tail 200 backend >&2 || true
exit 1
