# ScrolIT

> **건국대학교 컴퓨터공학부 졸업프로젝트 결과물**
>
> 졸업프로젝트 1·2 · 2026년 3월 ~ 2026년 12월

**ScrolIT**은 IT 뉴스 쇼츠 서비스입니다. RSS로 모은 IT 뉴스를 LLM이 3줄로 요약하고, 세로로 스와이프하는 카드 피드로 보여 줍니다.

- 🌐 서비스: https://dev.scroll-it.site
- 📦 공개 소스코드: https://github.com/ScrolIT/public

## 프로젝트 소개

IT 뉴스는 매일 쏟아지지만 기사 하나하나를 끝까지 읽을 시간은 부족합니다. ScrolIT은 다음 세 가지를 목표로 합니다.

1. **빠른 소비**: 긴 IT 뉴스를 3줄 요약 카드로 만들어 짧은 시간에 훑어볼 수 있게 합니다.
2. **믿을 수 있는 요약**: 요약 문장마다 원문 근거를 붙이고 3단계 검증을 통과한 요약만 내보냅니다.
3. **나에게 필요한 의미**: 같은 뉴스가 개발자, 비개발 IT 직군, 학생에게 각각 어떤 의미인지 직군별 관점으로 전달합니다.

## 주요 기능

### 1. 쇼츠형 뉴스 카드 피드
세로로 스와이프하며 IT 뉴스를 한 장씩 넘겨 봅니다. 카드 한 장에 제목, 카테고리, 핵심 3줄 요약을 담고, 원문 링크로 이어집니다.

### 2. 자동 수집과 AI 요약
매시간 RSS 피드 60개에서 새 기사를 수집하고 본문을 추출합니다. LLM이 기사마다 핵심 3줄을 만들고, 줄마다 원문 근거 문장을 붙입니다.

### 3. 요약 검증
근거 문장을 원문과 대조하고, 원문에 없는 숫자나 고유명사가 들어갔는지 규칙으로 검사합니다. 그다음 외부 검증 모델이 채점합니다. 검증에 실패하면 요약을 다시 생성하고, 통과한 카드만 피드에 내보냅니다.

### 4. 내게 미치는 영향 (직군별 관점)
같은 뉴스가 개발자, 비개발 IT 직군, 학생에게 각각 어떤 의미인지 한 줄로 보여 줍니다. 온보딩에서 고른 직군의 관점을 기본으로 보여 주고, 탭으로 다른 직군의 관점도 볼 수 있습니다.

### 5. 용어 풀이와 용어 사전
카드에 나온 전문 용어를 바로 풀이해 줍니다. 용어 정의는 사전 하나에 모아 다시 씁니다. 사용자가 모르는 용어로 표시한 것과 자주 나오는 용어부터 검수해 추가합니다.

### 6. 기사 임베딩과 피드 정렬
온보딩에서 고른 관심 카테고리 가중치와 발행 시각·신뢰도를 기준으로 피드를 정렬합니다.

- 기사 임베딩(제목 + 3줄 요약, `openai/text-embedding-3-small`, 1,536차원)은 비동기 백필 작업이 1분 간격으로 `pgvector`(`news_card_embedding`)에 저장합니다.
- 좋아요·북마크 등 행동 기록과 임베딩을 결합한 추천 랭킹은 추후 검색·질의응답 또는 개인화 실험에 활용하기 위해 현재는 제거된 상태입니다.

### 7. 좋아요와 북마크
좋아요와 북마크로 저장한 카드만 모아 다시 볼 수 있습니다. 이 기록은 개인화 추천에도 쓰입니다.

## 시스템 구성

```
RSS 피드 60개
  → crawler     매시간 새 기사 수집 · 본문 추출       → SQS (news-crawled)
  → poller      LLM 3줄 요약 · 근거 · 검증 · 직군별 관점 · 용어 → SQS (news-summarized)
  → storer      결과를 백엔드 내부 API로 저장, S3에 보관
  → backend     뉴스 카드 저장 · 임베딩 백필 · 피드 API (PostgreSQL + pgvector)
  → frontend    세로 스와이프 카드 피드 (PWA)
```

<img width="3368" height="1904" alt="system-architecture" src="https://github.com/user-attachments/assets/c3d8e527-39ed-4e3c-8f62-51c88ce75558" />


요약 모델은 로컬 GPU(RTX 3070 8GB)에서 llama.cpp로 서빙하는 **Gemma 4 26B-A4B-it (Q6_K)** 입니다. 수집이 밤과 새벽에 몰려 큐가 쌓이는 구간에만 모델 API 호출을 함께 사용합니다.

## 프로젝트 구조

| 디렉터리 | 내용 | 주요 기술 |
| --- | --- | --- |
| [`backend/`](backend/README.md) | 회원·인증, 뉴스 카드 저장(내부 API), 피드 조회, 기사 임베딩 백필, 좋아요·북마크 API | Java 17, Spring Boot 4, PostgreSQL 17 (pgvector), Flyway |
| `frontend-prototype/` | 세로 스와이프 카드 피드, 온보딩, 체류·넘김 추적 | React 19, TypeScript, Vite, Tailwind CSS, PWA |
| `summary-pipeline/` | 뉴스 처리 파이프라인 | Python, AWS Lambda, SQS, S3 |
| ├ [`crawler/`](summary-pipeline/crawler/README.md) | RSS 피드 수집과 본문 추출 | |
| ├ [`poller/`](summary-pipeline/poller/README.md) | LLM 요약 생성, 요약 검증, 결과 메시지 생성 | |
| ├ `llm/` | 요약 모델 서버 (llama.cpp, Gemma 4 26B) | Docker, CUDA |
| ├ [`storer/`](summary-pipeline/storer/README.md) | 요약 결과를 백엔드에 저장하고 S3에 보관 | |
| └ [`common/`](summary-pipeline/common/README.md) | 큐 메시지 JSON 스키마와 예시 | |
| [`infra/`](infra/README.md) | AWS 인프라 구성 (VPC, EC2, CloudFront, Lambda, SQS, S3, Route 53 등) | Terraform |
| [`scripts/`](scripts/README.md) | 로컬 개발·배포 보조 스크립트 | Bash, PowerShell |
| `docker-compose.yml` | 로컬 실행용 DB + 백엔드 구성 | Docker Compose |

## 실행 방법

각 구성 요소의 실행 방법은 해당 디렉터리의 README를 참고하세요.

- 백엔드: [`backend/README.md`](backend/README.md)
- 뉴스 처리 파이프라인: [`summary-pipeline/crawler/README.md`](summary-pipeline/crawler/README.md), [`summary-pipeline/poller/README.md`](summary-pipeline/poller/README.md)
- 인프라: [`infra/README.md`](infra/README.md)

빠르게 백엔드를 띄우려면 레포 루트에서 다음을 실행합니다.

```bash
cp .env.example .env      # 기본값으로도 동작합니다
docker compose up -d --build
```

## 팀원

| 이름 | GitHub |
| --- | --- |
| 문승우 | [@seungwoo1209](https://github.com/seungwoo1209) |
| 김진하 | [@jinhakim01](https://github.com/jinhakim01) |
| 이윤희 | [@lylylylh](https://github.com/lylylylh) |
