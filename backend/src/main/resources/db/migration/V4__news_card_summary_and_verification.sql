-- 요약 스키마 v3(#53): 카드 줄글 요약(summary) 저장 및 분석·통계용 검증 메타 테이블 분리.
-- 기존 행과 v1/v2 호환을 위해 news_card.summary 와 검증 상세 컬럼은 NULL 을 허용한다.
ALTER TABLE news_card
    ADD COLUMN summary TEXT;

CREATE TABLE news_card_verification (
    news_card_id      BIGINT       PRIMARY KEY REFERENCES news_card (id) ON DELETE CASCADE,
    schema_version    SMALLINT     NOT NULL,
    model             VARCHAR(100) NOT NULL,
    prompt_version    INT          NOT NULL,
    prompt_tokens     INT          NOT NULL,
    completion_tokens INT          NOT NULL,
    verifier_model    VARCHAR(100),
    verifier_version  INT,
    status            VARCHAR(20)  NOT NULL CHECK (status IN ('verified', 'unverified', 'pending')),
    attempts          SMALLINT,
    selected_attempt  SMALLINT,
    match_mode        VARCHAR(20)  CHECK (match_mode IN ('strict', 'soft')),
    lines             JSONB,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE INDEX idx_ncv_model_prompt ON news_card_verification (model, prompt_version, created_at DESC);
