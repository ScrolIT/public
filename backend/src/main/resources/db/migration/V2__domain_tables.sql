-- docs/erd.md (v3) 기준 도메인 테이블.
-- USER 는 Postgres 예약어라 테이블명을 users 로 쓴다.
-- 임베딩은 ERD 결정대로 AI 파이프라인 내부 스키마로 따로 관리하므로 여기 없다.

CREATE TABLE user_domain (
    id            SERIAL PRIMARY KEY,
    code          VARCHAR(30)  NOT NULL UNIQUE,
    name          VARCHAR(50)  NOT NULL,
    summary_depth VARCHAR(10)  NOT NULL CHECK (summary_depth IN ('shallow', 'medium', 'deep')),
    description   TEXT
);

CREATE TABLE category (
    id                    SERIAL PRIMARY KEY,
    code                  VARCHAR(30) NOT NULL UNIQUE,
    name                  VARCHAR(50) NOT NULL,
    image_prompt_template TEXT
);

CREATE TABLE users (
    id             BIGSERIAL PRIMARY KEY,
    email          VARCHAR(255) NOT NULL UNIQUE,
    password_hash  VARCHAR(255),
    auth_provider  VARCHAR(20)  NOT NULL DEFAULT 'local',
    nickname       VARCHAR(50)  NOT NULL,
    user_domain_id INT          NOT NULL REFERENCES user_domain (id),
    status         VARCHAR(20)  NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE TABLE news_card (
    id                  BIGSERIAL PRIMARY KEY,
    category_id         INT              NOT NULL REFERENCES category (id),
    title               VARCHAR(500)     NOT NULL,
    summary_line1       TEXT             NOT NULL,
    summary_line2       TEXT             NOT NULL,
    summary_line3       TEXT             NOT NULL,
    thumbnail_url       VARCHAR(1000),
    news_type           VARCHAR(20) CHECK (news_type IN ('release', 'business', 'trend', 'security', 'opinion')),
    credibility_score   DOUBLE PRECISION CHECK (credibility_score BETWEEN 0 AND 1),
    verification_status VARCHAR(20)      NOT NULL DEFAULT 'pending'
        CHECK (verification_status IN ('verified', 'unverified', 'pending')),
    published_at        TIMESTAMPTZ      NOT NULL,
    expires_at          TIMESTAMPTZ,
    is_promoted         BOOLEAN          NOT NULL DEFAULT false,
    created_at          TIMESTAMPTZ      NOT NULL DEFAULT now()
);
CREATE INDEX idx_news_card_published_at ON news_card (published_at DESC);

CREATE TABLE card_variant (
    id             BIGSERIAL PRIMARY KEY,
    news_card_id   BIGINT      NOT NULL REFERENCES news_card (id) ON DELETE CASCADE,
    user_domain_id INT         NOT NULL REFERENCES user_domain (id),
    summary_line1  TEXT        NOT NULL,
    summary_line2  TEXT        NOT NULL,
    summary_line3  TEXT        NOT NULL,
    perspective    TEXT,
    is_default     BOOLEAN     NOT NULL DEFAULT false,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (news_card_id, user_domain_id)
);
-- 카드당 폴백 변종은 하나만
CREATE UNIQUE INDEX uq_card_variant_default ON card_variant (news_card_id) WHERE is_default;

CREATE TABLE term (
    id                BIGSERIAL PRIMARY KEY,
    term              VARCHAR(200) NOT NULL UNIQUE,
    category_id       INT          NOT NULL REFERENCES category (id),
    plain_explanation TEXT         NOT NULL,
    example           TEXT,
    source            VARCHAR(20) CHECK (source IN ('llm', 'web_search', 'glossary_db')),
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE TABLE news_card_term (
    id           BIGSERIAL PRIMARY KEY,
    news_card_id BIGINT NOT NULL REFERENCES news_card (id) ON DELETE CASCADE,
    term_id      BIGINT NOT NULL REFERENCES term (id) ON DELETE CASCADE,
    UNIQUE (news_card_id, term_id)
);
CREATE INDEX idx_news_card_term_term ON news_card_term (term_id);

CREATE TABLE news_source_link (
    id            BIGSERIAL PRIMARY KEY,
    news_card_id  BIGINT        NOT NULL REFERENCES news_card (id) ON DELETE CASCADE,
    link_type     VARCHAR(20)   NOT NULL CHECK (link_type IN ('original', 'primary_source', 'reference')),
    source_type   VARCHAR(20)   NOT NULL CHECK (source_type IN ('github', 'blog', 'paper', 'docs', 'news')),
    title         VARCHAR(500)  NOT NULL,
    publisher     VARCHAR(200),
    url           VARCHAR(2000) NOT NULL,
    verified_fact TEXT
);
CREATE INDEX idx_news_source_link_card ON news_source_link (news_card_id);

CREATE TABLE user_category_pref (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT           NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    category_id INT              NOT NULL REFERENCES category (id),
    weight      DOUBLE PRECISION NOT NULL DEFAULT 1.0 CHECK (weight >= 0),
    UNIQUE (user_id, category_id)
);

CREATE TABLE user_interaction (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT      NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    news_card_id BIGINT      NOT NULL REFERENCES news_card (id) ON DELETE CASCADE,
    type         VARCHAR(20) NOT NULL CHECK (type IN ('view', 'dislike', 'skip', 'share', 'dwell')),
    reason_code  VARCHAR(30) CHECK (reason_code IN ('unclear', 'not_understood', 'not_interested', 'not_helpful')),
    dwell_ms     INT CHECK (dwell_ms >= 0),
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (reason_code IS NULL OR type = 'dislike')
);
CREATE INDEX idx_user_interaction_user ON user_interaction (user_id, created_at DESC);
CREATE INDEX idx_user_interaction_card ON user_interaction (news_card_id);

CREATE TABLE user_like (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT      NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    news_card_id BIGINT      NOT NULL REFERENCES news_card (id) ON DELETE CASCADE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, news_card_id)
);
CREATE INDEX idx_user_like_card ON user_like (news_card_id);

CREATE TABLE user_bookmark (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT      NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    news_card_id BIGINT      NOT NULL REFERENCES news_card (id) ON DELETE CASCADE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, news_card_id)
);

CREATE TABLE user_feedback (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT      NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    news_card_id BIGINT      NOT NULL REFERENCES news_card (id) ON DELETE CASCADE,
    rating       INT         NOT NULL CHECK (rating BETWEEN 1 AND 5),
    comment      TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 코드값 마스터 (api-spec 0장)
INSERT INTO user_domain (code, name, summary_depth, description) VALUES
    ('developer',       '개발자',         'deep',    '코드와 기술 스택 관점에서 깊이 있는 요약'),
    ('it_professional', '비개발 IT 직군', 'medium',  '업무/비즈니스 영향 중심 요약'),
    ('student',         '학생·취준생',    'shallow', '배경지식 위주의 쉬운 요약');

INSERT INTO category (code, name) VALUES
    ('ai',       'AI'),
    ('dev',      '개발'),
    ('tech',     '테크'),
    ('hardware', '하드웨어'),
    ('security', '보안'),
    ('policy',   '정책'),
    ('biz',      '비즈니스');
