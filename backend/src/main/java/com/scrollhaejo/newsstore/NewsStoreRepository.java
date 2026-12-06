package com.scrollhaejo.newsstore;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Optional;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.stereotype.Repository;

/**
 * 저장 API 의 쓰기 쿼리. 중복 메시지를 {@code ON CONFLICT (article_id) DO NOTHING} 한 문장으로 거르려고
 * JPA 대신 SQL 을 직접 쓴다. 서비스의 @Transactional 안에서 JPA 와 같은 트랜잭션에 참여한다.
 */
@Repository
@RequiredArgsConstructor
public class NewsStoreRepository {

    private final NamedParameterJdbcTemplate jdbc;

    public Optional<Integer> findCategoryId(String code) {
        List<Integer> ids = jdbc.queryForList(
                "SELECT id FROM category WHERE code = :code", new MapSqlParameterSource("code", code), Integer.class);
        return ids.stream().findFirst();
    }

    /** 새로 넣었으면 그 id, 같은 article_id 가 이미 있으면 빈 값. */
    public Optional<Long> insertCardIfAbsent(NewCard card) {
        MapSqlParameterSource params = new MapSqlParameterSource()
                .addValue("categoryId", card.categoryId())
                .addValue("articleId", card.articleId())
                .addValue("title", card.title())
                .addValue("summary", card.summary())
                .addValue("line1", card.summaryLines().get(0))
                .addValue("line2", card.summaryLines().get(1))
                .addValue("line3", card.summaryLines().get(2))
                .addValue("verificationStatus", card.verificationStatus())
                .addValue("credibilityScore", card.credibilityScore())
                .addValue("publishedAt", card.publishedAt());
        List<Long> ids = jdbc.queryForList("""
                INSERT INTO news_card
                    (category_id, article_id, title, summary, summary_line1, summary_line2, summary_line3,
                     verification_status, credibility_score, published_at)
                VALUES (:categoryId, :articleId, :title, :summary, :line1, :line2, :line3,
                        :verificationStatus, :credibilityScore, :publishedAt)
                ON CONFLICT (article_id) DO NOTHING
                RETURNING id
                """, params, Long.class);
        return ids.stream().findFirst();
    }

    public Optional<Long> findCardIdByArticleId(String articleId) {
        List<Long> ids = jdbc.queryForList("SELECT id FROM news_card WHERE article_id = :articleId",
                new MapSqlParameterSource("articleId", articleId), Long.class);
        return ids.stream().findFirst();
    }

    public void insertSourceLink(long newsCardId, NewSourceLink link) {
        jdbc.update("""
                INSERT INTO news_source_link (news_card_id, link_type, source_type, title, publisher, url)
                VALUES (:newsCardId, :linkType, :sourceType, :title, :publisher, :url)
                """, new MapSqlParameterSource()
                .addValue("newsCardId", newsCardId)
                .addValue("linkType", link.linkType())
                .addValue("sourceType", link.sourceType())
                .addValue("title", link.title())
                .addValue("publisher", link.publisher())
                .addValue("url", link.url()));
    }

    public void insertVerification(long newsCardId, NewVerification v) {
        jdbc.update("""
                INSERT INTO news_card_verification
                    (news_card_id, schema_version, model, prompt_version, prompt_tokens, completion_tokens,
                     verifier_model, verifier_version, status, attempts, selected_attempt, match_mode, lines)
                VALUES (:newsCardId, :schemaVersion, :model, :promptVersion, :promptTokens, :completionTokens,
                        :verifierModel, :verifierVersion, :status, :attempts, :selectedAttempt, :matchMode,
                        CAST(:lines AS jsonb))
                """, new MapSqlParameterSource()
                .addValue("newsCardId", newsCardId)
                .addValue("schemaVersion", v.schemaVersion())
                .addValue("model", v.model())
                .addValue("promptVersion", v.promptVersion())
                .addValue("promptTokens", v.promptTokens())
                .addValue("completionTokens", v.completionTokens())
                .addValue("verifierModel", v.verifierModel())
                .addValue("verifierVersion", v.verifierVersion())
                .addValue("status", v.status())
                .addValue("attempts", v.attempts())
                .addValue("selectedAttempt", v.selectedAttempt())
                .addValue("matchMode", v.matchMode())
                .addValue("lines", v.linesJson()));
    }

    public record NewCard(int categoryId, String articleId, String title, String summary, List<String> summaryLines,
                          String verificationStatus, Double credibilityScore, OffsetDateTime publishedAt) {
    }

    public record NewSourceLink(String linkType, String sourceType, String title, String publisher, String url) {
    }

    public record NewVerification(int schemaVersion, String model, int promptVersion,
                                  int promptTokens, int completionTokens,
                                  String verifierModel, int verifierVersion,
                                  String status, int attempts, int selectedAttempt,
                                  String matchMode, String linesJson) {
    }
}
