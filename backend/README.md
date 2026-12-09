# scrollhaejo backend

Spring Boot 4.1.1 / Java 17 / Gradle (Kotlin DSL) / PostgreSQL 17 / Flyway

## 사전 준비

- JDK 17 (Gradle 은 `./gradlew` 래퍼가 알아서 받는다)
- Docker Desktop

## 실행

### 1. 전부 컨테이너로 (DB + 앱)

레포 루트에서:

```bash
cp .env.example .env      # 값을 바꾸고 싶을 때만. 없어도 기본값으로 동작한다.
docker compose up -d --build
```

- 앱: http://localhost:8080
- DB: `localhost:5432` (db `scrollhaejo`, user/password `scrollhaejo`)

코드를 고치면 이미지를 다시 만들어야 반영된다: `docker compose up -d --build backend`

### 2. DB 만 컨테이너로, 앱은 IDE / Gradle 로 (개발 중 권장)

재빌드 없이 바로 반영되므로 개발 중에는 이쪽이 빠르다.

```bash
docker compose up -d db          # 레포 루트에서
cd backend && ./gradlew bootRun
```

`application.yml` 의 DB 접속 기본값이 `localhost:5432` 라서 별도 설정 없이 붙는다.

## 확인

```bash
curl http://localhost:8080/actuator/health   # 앱 + DB 커넥션 상태
curl http://localhost:8080/api/health/db     # 실제 DB 왕복 (Flyway 로 넣은 행이 보이면 정상)
```

## 설정

접속 정보는 환경변수로 덮어쓴다. 기본값은 `application.yml` 에 있다.

| 변수 | 기본값 |
| --- | --- |
| `DB_URL` | `jdbc:postgresql://localhost:5432/scrollhaejo` |
| `DB_USERNAME` | `scrollhaejo` |
| `DB_PASSWORD` | `scrollhaejo` |
| `SERVER_PORT` | `8080` |
| `JWT_SECRET` | 로컬 개발용 고정값 (dev/운영에서는 반드시 32바이트 이상 값으로 덮어쓴다) |
| `JWT_ACCESS_TOKEN_TTL` | `1h` |
| `INTERNAL_API_TOKEN` | 없음. 내부 저장 API 공유 토큰(로컬·테스트용 고정값) |
| `INTERNAL_API_TOKEN_PARAMETER` | 없음. 토큰을 담은 SSM SecureString 이름. dev 서버는 `/scrolit/dev/internal-api-token` |
| `AWS_REGION` | `ap-northeast-2` (SSM 리전) |
| `OPENAI_API_KEY` | 없음. 기사 임베딩(피드 개인화)용. 없으면 임베딩 채우기가 꺼지고 피드는 최신순 위주로 동작한다 (`docs/recommendation-design.md`) |
| `EMBEDDING_MODEL` | `text-embedding-3-small`. 바꾸면 `news_card_embedding` 의 벡터 차원도 바꿔야 한다 |

## 내부 저장 API

요약 결과 저장 Lambda(`summary-pipeline/storer`)가 SQS `news-summarized` 메시지마다
`POST /internal/news` 를 한 번씩 부른다. 본문은 메시지 그대로이고, 헤더 `X-Internal-Token` 에 공유 토큰을 넣는다.
`news_card` 1행과 `news_source_link` 1행을 한 트랜잭션으로 저장한다. 대응표와 결정 사항은 GitHub 이슈 #21 에 있다.

| 상황 | 응답 |
| --- | --- |
| 새로 저장함 | `201` `{"id": <news_card.id>}` |
| 같은 `article_id` 가 이미 있음 | `200` `{"id": <기존 id>}` (아무것도 바꾸지 않는다) |
| 메시지 형식이 맞지 않음 | `400` |
| 토큰이 없거나 틀림 | `401` |
| 서버에 토큰이 설정되지 않음(값 없음 또는 placeholder `unset`) | `503` |
| DB 오류 등 | `5xx` |

- 메시지 버전: `schema_version` 3 만 받는다(구버전 v1/v2 지원은 2026-12-06 에 제거). `summary.category` 로 카테고리를, `summary.summary` 줄글 요약을 `news_card.summary` 에 저장한다.
  `verification.status`(`verified`/`unverified`) 는 `news_card.verification_status` 에, 세 줄 평균은 `news_card.credibility_score` 에 저장한다.
  생성·검증 메타데이터와 시도별 상세(`analysis`), 근거(`evidence`)는 DB 에 저장하지 않고 저장 Lambda 가 S3 아카이브(Athena 조회용)에 적재한다(#63, 기존 `news_card_verification` 테이블은 V5 에서 제거).
- 고정값: `link_type` 은 `original`, `source_type` 은 `blog`. `published_at` 이 null 이면 `crawled_at` 을 쓴다.
- 길이: 제목(`VARCHAR(500)`)과 출처 이름(`VARCHAR(200)`)은 넘으면 자르고, URL 이 2000자를 넘으면 잘린 링크가 되므로 400 으로 거부한다.
- 토큰은 `INTERNAL_API_TOKEN` → `INTERNAL_API_TOKEN_PARAMETER` 순으로 고른다. SSM 값은 5분마다 다시 읽고,
  틀린 토큰이 오면 30초에 한 번까지 바로 다시 읽으므로 `put-internal-api-token.sh --rotate` 뒤에 재배포가 필요 없다.
- `GET /api/health/news-store` 는 인증 없이 열려 있고, 쓸 수 있는 토큰과 기본 카테고리가 있으면 200, 아니면 503 이다.
  `wake-dev.yml` 은 200 일 때만 저장 Lambda 의 이벤트 소스 매핑을 켠다.

```bash
INTERNAL_API_TOKEN=local-token ./gradlew bootRun
curl -i http://localhost:8080/api/health/news-store
curl -i -X POST http://localhost:8080/internal/news \
  -H "Content-Type: application/json" -H "X-Internal-Token: local-token" \
  --data @../summary-pipeline/common/examples/news-summarized.json
```

## DB 스키마

스키마는 Flyway 가 소유한다. `spring.jpa.hibernate.ddl-auto` 는 `validate` 라서
엔티티와 실제 테이블이 어긋나면 기동 단계에서 바로 실패한다.

- 마이그레이션 위치: `src/main/resources/db/migration`
- 파일명 규칙: `V<번호>__<설명>.sql` (예: `V3__news_card_article_id.sql`)
- **이미 적용된 파일은 수정하지 않는다.** 바꿔야 하면 새 번호로 추가한다.

### pgvector

DB 이미지는 `pgvector/pgvector:pg17-trixie` 이다(피드 개인화, `V6__recommendation.sql`). `postgres:17` 과 메이저 버전이 같아
기존 볼륨을 그대로 쓴다. `-trixie` 는 `postgres:17` 과 glibc 버전을 맞추려고 붙인다(태그 없는 `pg17` 은 bookworm 이라 collation 경고가 난다). 예전 이미지로 띄운 로컬 DB 는 `docker compose up -d db` 로 컨테이너를 다시 만들면 된다.
이미지를 바꾸지 않고 백엔드를 띄우면 V6 의 `CREATE EXTENSION vector` 에서 Flyway 가 실패한다.

## 알려진 사항

- API 는 `docs/api-spec.md` 를 따른다 (Base path `/api/v1`, `Authorization: Bearer <JWT>`).
  비로그인 허용은 `POST /auth/signup`, `POST /auth/login`, `GET /categories`, `GET /domains` 뿐이다.
- 뉴스 카드와 원문 링크는 내부 저장 API(`POST /internal/news`)로만 쓴다. 변종과 용어는 아직 쓰는 경로가 없다.
- `ScrollhaejoApplicationTests` 는 컨텍스트를 띄우므로 DB 가 실행 중이어야 통과한다.
  그래서 Docker 이미지 빌드는 `bootJar -x test` 로 테스트를 건너뛴다.
