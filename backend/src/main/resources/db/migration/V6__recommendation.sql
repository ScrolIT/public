-- 뉴스 카드 피드 개인화(docs/recommendation-design.md).
-- pgvector 확장이 필요하다. DB 이미지는 pgvector/pgvector:pg17 이어야 한다(docker-compose.yml).
CREATE EXTENSION IF NOT EXISTS vector;

-- 기사 임베딩. 백엔드 스케줄러(EmbeddingBackfillJob)가 "제목 + 핵심 3줄" 로 만들어 채운다.
-- news_card 에 컬럼으로 두지 않은 이유: 임베딩이 늦게 채워지고, JPA 엔티티가 vector 타입을 몰라도 되게 하려고.
-- 차원(1536)은 text-embedding-3-small 기준이다. 모델을 바꾸면 차원도 함께 바꾸는 마이그레이션이 필요하다.
CREATE TABLE news_card_embedding (
    news_card_id BIGINT       PRIMARY KEY REFERENCES news_card (id) ON DELETE CASCADE,
    model        VARCHAR(100) NOT NULL,
    embedding    vector(1536) NOT NULL,
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX idx_news_card_embedding_hnsw ON news_card_embedding USING hnsw (embedding vector_cosine_ops);

-- 버전을 붙인 추천 파라미터 세트. active 인 행은 최대 하나다.
-- 값을 바꿀 때는 기존 행을 고치지 말고 새 버전을 넣은 뒤 active 를 옮긴다(로그와 버전별로 비교하기 위해).
CREATE TABLE recommendation_param_set (
    version    VARCHAR(30) PRIMARY KEY,
    params     JSONB       NOT NULL,
    active     BOOLEAN     NOT NULL DEFAULT false,
    note       TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX uq_recommendation_param_set_active ON recommendation_param_set (active) WHERE active;

-- 초기값. 전부 예시값이며 사용자 테스트 로그를 보고 새 버전으로 조정한다.
INSERT INTO recommendation_param_set (version, params, active, note) VALUES ('v1', '{
  "signals": {
    "like": 2, "bookmark": 2, "share": 2,
    "complete": 1, "term_open": 1, "source_open": 1,
    "quick_skip": -1, "dislike": -2
  },
  "quickSkipMs": 3000,
  "signalLookbackDays": 30,
  "positiveThreshold": 1,
  "maxPositivesPerCategory": 50,
  "weight": {
    "unselected": 0.3, "noOnboarding": 1.0,
    "learningRate": 0.05, "min": 0.05, "max": 3.0
  },
  "decay": { "r": 0.5, "periodHours": 24, "epsilon": 0.05 },
  "coldStartDays": 7,
  "annK": 50,
  "explore": { "every": 5, "popularHours": 48 },
  "fallbackSimilarity": 0.5
}', true, '초기값(설계 문서 기본안)');

-- 피드 노출 로그. 한 번의 피드 요청(feed_id)에 속한 페이지들이 같은 feed_id 를 쓰고,
-- 다음 페이지는 같은 feed_id 로 이미 노출한 카드를 뺀다.
CREATE TABLE feed_impression (
    id            BIGSERIAL PRIMARY KEY,
    feed_id       UUID             NOT NULL,
    user_id       BIGINT           NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    news_card_id  BIGINT           NOT NULL REFERENCES news_card (id) ON DELETE CASCADE,
    param_version VARCHAR(30)      NOT NULL REFERENCES recommendation_param_set (version),
    position      INT              NOT NULL,
    slot          VARCHAR(20)      NOT NULL CHECK (slot IN ('interest', 'explore', 'fallback')),
    score         DOUBLE PRECISION,
    created_at    TIMESTAMPTZ      NOT NULL DEFAULT now()
);
CREATE INDEX idx_feed_impression_feed ON feed_impression (feed_id);
CREATE INDEX idx_feed_impression_user ON feed_impression (user_id, created_at DESC);

-- 행동 로그: 새 신호 타입과, 기록 시점의 파라미터 버전.
ALTER TABLE user_interaction DROP CONSTRAINT user_interaction_type_check;
ALTER TABLE user_interaction ADD CONSTRAINT user_interaction_type_check
    CHECK (type IN ('view', 'dislike', 'skip', 'share', 'dwell', 'complete', 'term_open', 'source_open'));
ALTER TABLE user_interaction
    ADD COLUMN param_version VARCHAR(30) REFERENCES recommendation_param_set (version);
CREATE INDEX idx_user_interaction_user_card ON user_interaction (user_id, news_card_id);
