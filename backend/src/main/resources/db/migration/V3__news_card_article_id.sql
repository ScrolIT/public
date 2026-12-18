-- 요약 결과 저장 API(POST /internal/news)가 쓰는 기사 키. GitHub 이슈 #21.
-- article_id 는 크롤러가 정규화한 URL 의 SHA-256(소문자 hex 64자)이다.
-- 같은 메시지가 두 번 와도 한 번만 저장하도록 UNIQUE 로 두고 ON CONFLICT 의 대상으로 쓴다.
-- 이 컬럼이 생기기 전에 들어간 행이 있으므로 NULL 을 허용한다. PostgreSQL 은 NULL 끼리 중복으로 보지 않는다.
ALTER TABLE news_card
    ADD COLUMN article_id CHAR(64)
        CONSTRAINT uq_news_card_article_id UNIQUE
        CONSTRAINT ck_news_card_article_id CHECK (article_id ~ '^[0-9a-f]{64}$');
