-- 환경 세팅 검증용 최소 스키마.
-- 실제 도메인 테이블(news, news_cards, user_profile, source_chunks)은 ERD 확정 후 V2 로 추가한다.
-- pgvector 가 필요해지는 시점에 이미지를 pgvector/pgvector:pg17 로 바꾸고
-- `CREATE EXTENSION IF NOT EXISTS vector;` 를 별도 마이그레이션으로 넣는다.

CREATE TABLE health_check (
    id         BIGSERIAL PRIMARY KEY,
    note       TEXT        NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO health_check (note) VALUES ('flyway migration applied');
