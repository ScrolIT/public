# ScrolIT backend

ScrolIT의 API 서버입니다. 회원·인증, 뉴스 카드 저장, 개인화 피드, 좋아요·북마크, 용어 사전을 담당합니다.

| 구분 | 기술 |
| --- | --- |
| 언어·프레임워크 | Java 17, Spring Boot 4.1.1 (Web MVC, Data JPA, Security, Validation, Actuator) |
| DB | PostgreSQL 17 + pgvector, Flyway |
| 인증 | JWT (HS256) |
| 외부 연동 | OpenAI Embeddings API (기사 임베딩), AWS SSM Parameter Store (내부 API 토큰) |
| 빌드·배포 | Gradle (Kotlin DSL), Docker |

## 패키지 구성

`src/main/java/com/scrollhaejo` 아래를 기능별로 나눕니다.

| 패키지 | 역할 |
| --- | --- |
| `auth`, `user` | 회원가입·로그인, 프로필, 직군, 관심 카테고리 |
| `card` | 피드와 카드 상세 조회 |
| `recommendation` | 관심 모델 계산, 후보 검색, 순위 결정, 기사 임베딩 배치 |
| `interaction`, `engagement`, `feedback` | 행동 로그, 좋아요·북마크, 사용자 의견 |
| `term`, `category`, `meta` | 용어 사전, 카테고리·직군 목록 |
| `newsstore` | 요약 결과를 받는 내부 저장 API |
| `config`, `common`, `health` | 보안 설정, 공통 응답·오류 처리, 상태 확인 |

## 로컬 실행

JDK 17과 Docker가 필요합니다. Gradle은 래퍼(`./gradlew`)가 내려받습니다.

### DB만 컨테이너로 실행 (개발 중 권장)

코드를 고친 뒤 이미지를 다시 빌드하지 않아도 됩니다. 레포 루트에서 실행합니다.

```bash
docker compose up -d db
cd backend
./gradlew bootRun
```

### DB와 앱을 모두 컨테이너로 실행

레포 루트에서 실행합니다. 코드를 고치면 `docker compose up -d --build backend`로 이미지를 다시 만듭니다.

```bash
cp .env.example .env      # 선택. 없어도 로컬 기본값으로 동작합니다.
docker compose up -d --build
```

### 동작 확인

```bash
curl http://localhost:8080/actuator/health   # "status":"UP" 이면 정상
```

## 설정

환경변수로 설정합니다. **아래 기본값은 로컬 개발 전용입니다.** 외부에서 접근할 수 있는 환경에서는 `DB_PASSWORD`와 `JWT_SECRET`을 반드시 별도의 값으로 바꾸고, 실제 값은 커밋하지 않습니다.

| 변수 | 로컬 기본값 | 설명 |
| --- | --- | --- |
| `DB_URL` | `jdbc:postgresql://localhost:5432/scrollhaejo` | DB 접속 주소 |
| `DB_USERNAME` / `DB_PASSWORD` | `application.yml` 참고 | DB 계정 |
| `SERVER_PORT` | `8080` | 서버 포트 |
| `JWT_SECRET` | `application.yml` 참고 | JWT 서명 키 (32바이트 이상) |
| `JWT_ACCESS_TOKEN_TTL` | `1h` | access token 수명 |
| `INTERNAL_API_TOKEN` | 없음 | 내부 저장 API 공유 토큰. 로컬·테스트용 |
| `INTERNAL_API_TOKEN_PARAMETER` | 없음 | 공유 토큰을 담은 SSM SecureString 이름. `INTERNAL_API_TOKEN`이 없을 때 사용 |
| `AWS_REGION` | `ap-northeast-2` | SSM 리전 |
| `OPENAI_API_KEY` | 없음 | 기사 임베딩용. 없으면 임베딩 배치를 실행하지 않음 |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | 바꾸면 `news_card_embedding`의 벡터 차원과 기존 행도 함께 바꿔야 함 |

Docker Compose로 실행할 때 DB 계정은 루트 `.env`의 `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`로 바꿉니다. Compose가 이 값을 `DB_*` 변수로 전달합니다.

## API

서비스 API의 기본 경로는 `/api/v1`입니다. "공개"가 아닌 API는 `Authorization: Bearer <JWT>` 헤더가 필요합니다.

| 메서드 | 경로 | 설명 | 인증 |
| --- | --- | --- | --- |
| POST | `/auth/signup` | 회원가입 | 공개 |
| POST | `/auth/login` | 로그인, JWT 발급 | 공개 |
| GET | `/categories` | 카테고리 목록 | 공개 |
| GET | `/domains` | 직군 목록 | 공개 |
| GET, PATCH | `/users/me` | 내 정보 조회·수정 | JWT |
| GET | `/feed` | 개인화 피드 (커서 페이지네이션) | JWT |
| GET | `/cards/{cardId}` | 카드 상세 | JWT |
| POST, DELETE | `/cards/{cardId}/like` | 좋아요 등록·취소 | JWT |
| POST, DELETE | `/cards/{cardId}/bookmark` | 북마크 등록·취소 | JWT |
| GET | `/me/bookmarks` | 북마크한 카드 목록 | JWT |
| POST | `/interactions` | 조회·체류·넘김 등 행동 기록 | JWT |
| GET | `/terms` | 용어 검색 | JWT |
| POST | `/feedback` | 사용자 의견 등록 | JWT |

`/api/v1` 밖에는 상태 확인용 `/actuator/health`, `/api/health/db`, `/api/health/news-store`(공개)와 아래의 내부 저장 API가 있습니다.

## 개인화 피드

1. 최근 행동 기록으로 카테고리 가중치와 관심 벡터를 계산합니다.
2. pgvector로 관심 벡터와 가까운 기사를 찾고, 최신 기사를 후보에 더합니다.
3. 관심도와 시간 감쇠로 순위를 정하고, 일정 간격으로 관심 밖 카테고리의 인기 기사를 섞습니다.
4. 노출한 카드를 파라미터 버전과 함께 `feed_impression`에 기록합니다. 같은 피드의 다음 페이지에서는 이미 노출한 카드를 제외합니다.

추천 파라미터는 `recommendation_param_set` 테이블에서 버전으로 관리합니다. 값을 바꿀 때는 기존 행을 고치지 않고 새 버전을 추가한 뒤 `active`를 옮깁니다.

기사 임베딩은 백그라운드 작업이 1분 간격으로 채웁니다. 입력은 제목과 핵심 3줄입니다. 임베딩이 없는 기사도 최신 기사 후보로 피드에 나올 수 있습니다.

## 내부 저장 API

`summary-pipeline/storer`가 요약 결과 메시지마다 `POST /internal/news`를 호출합니다. 공유 토큰은 `X-Internal-Token` 헤더로 보냅니다.

메시지 하나를 한 트랜잭션으로 저장합니다.

| 테이블 | 저장 내용 |
| --- | --- |
| `news_card` | 제목, 요약, 핵심 3줄, 카테고리, 검증 상태, 신뢰도 점수(세 줄 점수의 평균) |
| `news_source_link` | 원문 링크 |
| `card_variant` | 직군별 영향 (`impacts`가 있을 때) |
| `term`, `news_card_term` | 용어 풀이와 카드 연결 (`terms`가 있을 때). 이미 있는 용어의 풀이는 유지 |

| 상황 | 응답 |
| --- | --- |
| 새로 저장함 | `201` `{"id": <카드 id>}` |
| 같은 `article_id`가 이미 있음 | `200` `{"id": <기존 카드 id>}` (변경 없음) |
| 메시지 형식이 맞지 않음 | `400` |
| 토큰이 없거나 틀림 | `401` |
| 서버에 토큰이 설정되지 않음 | `503` |
| 그 밖의 서버 오류 | `5xx` |

- `schema_version` 3만 받습니다. 메시지 예시는 [`news-summarized.json`](../summary-pipeline/common/examples/news-summarized.json)에 있습니다.
- 제목은 500자, 출처 이름은 200자를 넘으면 자릅니다. URL이 2000자를 넘으면 `400`을 반환합니다.
- `published_at`이 없으면 `crawled_at`을 게시 시각으로 씁니다.
- 근거 문장과 생성·검증 상세는 DB에 저장하지 않습니다.
- `GET /api/health/news-store`는 토큰과 기본 카테고리가 준비되면 `200`, 아니면 `503`을 반환합니다.

로컬에서 호출하려면 `backend/`에서 서버를 띄우고, 다른 터미널의 같은 디렉터리에서 요청합니다.

```bash
INTERNAL_API_TOKEN=local-token ./gradlew bootRun
```

```bash
curl -i -X POST http://localhost:8080/internal/news \
  -H "Content-Type: application/json" -H "X-Internal-Token: local-token" \
  --data @../summary-pipeline/common/examples/news-summarized.json
```

## DB 스키마

Flyway가 스키마를 관리합니다. JPA는 `ddl-auto: validate`로 설정되어 있어 엔티티와 테이블이 다르면 앱이 기동하지 않습니다.

- 마이그레이션 위치: `src/main/resources/db/migration`
- 파일명: `V<번호>__<설명>.sql`
- 이미 적용된 파일은 수정하지 않고 새 번호로 추가합니다.

DB 이미지는 pgvector가 포함된 `pgvector/pgvector:pg17-trixie`를 사용합니다. 일반 `postgres:17` 이미지에서는 `V6` 마이그레이션이 실패합니다. 예전 이미지로 만든 로컬 DB는 `docker compose up -d db`로 컨테이너를 다시 만들면 되고, 기존 볼륨은 그대로 사용합니다.

## 테스트

`@SpringBootTest` 통합 테스트가 실제 DB에 연결하므로 DB를 먼저 실행합니다.

```bash
docker compose up -d db   # 레포 루트에서
cd backend
./gradlew test
```

Docker 이미지를 빌드할 때는 DB가 없으므로 테스트를 건너뜁니다(`bootJar -x test`).
