-- 추천 랭킹(파라미터 세트, 노출 로그, 확장 행동 신호)을 제거하고
-- 기사 임베딩(pgvector, news_card_embedding)만 유지한다.
ALTER TABLE user_interaction DROP COLUMN param_version;
-- V6 에서만 허용하던 확장 신호는 새 CHECK 제약을 통과하지 못하므로 제약을 좁히기 전에 지운다.
DELETE FROM user_interaction WHERE type IN ('complete', 'term_open', 'source_open');
ALTER TABLE user_interaction DROP CONSTRAINT user_interaction_type_check;
ALTER TABLE user_interaction ADD CONSTRAINT user_interaction_type_check
    CHECK (type IN ('view', 'dislike', 'skip', 'share', 'dwell'));
DROP INDEX IF EXISTS idx_user_interaction_user_card;

DROP TABLE feed_impression;
DROP TABLE recommendation_param_set;
