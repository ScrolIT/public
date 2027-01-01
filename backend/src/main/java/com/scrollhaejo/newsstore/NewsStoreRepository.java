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

    /**
     * 직군별 영향 한 줄을 card_variant 에 넣는다. 피드는 내 직군 변종의 3줄을 우선 보여 주므로 카드의 3줄을 그대로 복사한다.
     * 해당 code 의 user_domain 이 없으면 아무것도 넣지 않고 false 를 돌려준다.
     */
    public boolean insertVariant(long newsCardId, String domainCode, List<String> summaryLines, String perspective) {
        int rows = jdbc.update("""
                INSERT INTO card_variant
                    (news_card_id, user_domain_id, summary_line1, summary_line2, summary_line3, perspective)
                SELECT :newsCardId, d.id, :line1, :line2, :line3, :perspective
                FROM user_domain d WHERE d.code = :domainCode
                """, new MapSqlParameterSource()
                .addValue("newsCardId", newsCardId)
                .addValue("domainCode", domainCode)
                .addValue("line1", summaryLines.get(0))
                .addValue("line2", summaryLines.get(1))
                .addValue("line3", summaryLines.get(2))
                .addValue("perspective", perspective));
        return rows == 1;
    }

    /**
     * 괄호 풀이를 뗀 이름이 같은 용어의 id. "LLM" 과 "LLM (대규모 언어 모델)" 은 같은 용어로 본다.
     *
     * @param baseName 소문자로 바꾸고 괄호 풀이를 뗀 이름
     */
    public Optional<Long> findTermId(String baseName) {
        List<Long> ids = jdbc.queryForList("""
                SELECT id FROM term
                WHERE regexp_replace(lower(term), '\\s*\\([^()]*\\)\\s*$', '') = :baseName
                ORDER BY id LIMIT 1
                """, new MapSqlParameterSource("baseName", baseName), Long.class);
        return ids.stream().findFirst();
    }

    /** 새로 넣었으면 그 id, 같은 이름이 이미 있으면 빈 값. */
    public Optional<Long> insertTermIfAbsent(String name, int categoryId, String definition, String example) {
        List<Long> ids = jdbc.queryForList("""
                INSERT INTO term (term, category_id, plain_explanation, example, source)
                VALUES (:name, :categoryId, :definition, :example, 'llm')
                ON CONFLICT (term) DO NOTHING
                RETURNING id
                """, new MapSqlParameterSource()
                .addValue("name", name)
                .addValue("categoryId", categoryId)
                .addValue("definition", definition)
                .addValue("example", example), Long.class);
        return ids.stream().findFirst();
    }

    public void linkTerm(long newsCardId, long termId) {
        jdbc.update("""
                INSERT INTO news_card_term (news_card_id, term_id) VALUES (:newsCardId, :termId)
                ON CONFLICT DO NOTHING
                """, new MapSqlParameterSource()
                .addValue("newsCardId", newsCardId)
                .addValue("termId", termId));
    }

    public record NewCard(int categoryId, String articleId, String title, String summary, List<String> summaryLines,
                          String verificationStatus, Double credibilityScore, OffsetDateTime publishedAt) {
    }

    public record NewSourceLink(String linkType, String sourceType, String title, String publisher, String url) {
    }
}
