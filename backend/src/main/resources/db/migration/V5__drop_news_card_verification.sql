-- 분석 전용 news_card_verification 테이블 제거 (#63).
-- 요약·검증 상세는 저장 Lambda가 S3 아카이브(Athena)에 적재하며,
-- 기존 행은 S3 legacy/news_card_verification-2026-12-06.jsonl 로 백업했다.
DROP TABLE IF EXISTS news_card_verification;
