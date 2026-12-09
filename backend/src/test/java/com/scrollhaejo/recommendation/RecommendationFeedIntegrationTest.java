package com.scrollhaejo.recommendation;

import static org.assertj.core.api.Assertions.assertThat;

import com.scrollhaejo.interaction.InteractionController;
import com.scrollhaejo.interaction.InteractionRequest;
import java.sql.Timestamp;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.annotation.Transactional;

/**
 * 실제 DB(pgvector)에서 추천 SQL 과 피드 흐름을 확인한다. 테스트마다 롤백한다.
 * 로컬 DB 에 다른 카드가 있어도 깨지지 않도록 이 테스트가 넣은 카드끼리의 순서만 본다.
 */
@SpringBootTest
@Transactional
class RecommendationFeedIntegrationTest {

    @Autowired
    JdbcTemplate jdbc;
    @Autowired
    RecommendationService recommendationService;
    @Autowired
    RecommendationRepository repository;
    @Autowired
    InteractionController interactionController;

    long userId;
    Map<String, Integer> category;
    long liked;
    long similar;
    long otherTopic;
    long otherCategory;
    long noEmbedding;
    long old;

    @BeforeEach
    void setUp() {
        category = Map.of(
                "ai", categoryId("ai"),
                "security", categoryId("security"),
                "dev", categoryId("dev"));
        userId = jdbc.queryForObject("""
                INSERT INTO users (email, nickname, user_domain_id)
                VALUES (?, 'rec-test', (SELECT id FROM user_domain WHERE code = 'developer'))
                RETURNING id
                """, Long.class, "rec-" + System.nanoTime() + "@test.local");
        // 온보딩에서 AI 만 골랐다.
        jdbc.update("INSERT INTO user_category_pref (user_id, category_id, weight) VALUES (?, ?, 1.0)",
                userId, category.get("ai"));

        OffsetDateTime now = OffsetDateTime.now();
        // 미래 시각으로 넣어 로컬 DB 의 다른 카드보다 항상 최신이 되게 한다.
        liked = card("ai", now.plusMinutes(5), axis(0, 0.0f));
        similar = card("ai", now.plusMinutes(4), axis(0, 0.1f));
        otherTopic = card("ai", now.plusMinutes(4), axis(1, 0.0f));
        otherCategory = card("security", now.plusMinutes(4), axis(0, 0.1f));
        noEmbedding = card("dev", now.plusMinutes(3), null);
        old = card("ai", now.minusDays(10), axis(0, 0.0f));
        // 관심 밖 카테고리 기사 몇 개 더. 탐색 자리가 올 때까지 남아 있게 한다.
        card("dev", now.plusMinutes(2), axis(5, 0.0f));
        card("dev", now.plusMinutes(2), axis(6, 0.0f));

        jdbc.update("INSERT INTO user_like (user_id, news_card_id) VALUES (?, ?)", userId, liked);
        jdbc.update("INSERT INTO user_interaction (user_id, news_card_id, type) VALUES (?, ?, 'view')", userId, liked);
    }

    @Test
    void ranksByInterestExcludesSeenAndLogsImpressions() {
        RecommendationService.FeedPage first = recommendationService.nextPage(userId, null, 50);

        List<Long> ids = first.cardIds();
        assertThat(ids).doesNotContain(liked);                               // 본 기사
        assertThat(ids).contains(similar, otherTopic, otherCategory, noEmbedding);
        // 좋아한 기사와 닮은 AI 기사 > 다른 주제 AI 기사, 가중치 높은 AI > 같은 주제의 보안 기사
        assertThat(ids.indexOf(similar)).isLessThan(ids.indexOf(otherTopic));
        assertThat(ids.indexOf(similar)).isLessThan(ids.indexOf(otherCategory));
        // t_max(≈104시간) 밖 기사는 점수 후보가 아니라 맨 뒤 채우기로만 나온다
        if (ids.contains(old)) {
            assertThat(slotOf(first, old)).isEqualTo("fallback");
        }

        Integer logged = jdbc.queryForObject("""
                SELECT count(*) FROM feed_impression WHERE feed_id = CAST(? AS uuid) AND param_version = 'v1'
                """, Integer.class, first.nextCursor() == null ? feedIdOf(similar) : first.nextCursor());
        assertThat(logged).isEqualTo(ids.size());
    }

    @Test
    void nextPageDoesNotRepeatCardsAndKeepsExploreRhythm() {
        RecommendationService.FeedPage first = recommendationService.nextPage(userId, null, 3);
        assertThat(first.hasNext()).isTrue();
        RecommendationService.FeedPage second = recommendationService.nextPage(userId, first.nextCursor(), 3);

        assertThat(second.cardIds()).doesNotContainAnyElementsOf(first.cardIds());
        // 피드 5번째 자리 = 두 번째 페이지 2번째 카드. 관심 밖(가중치 평균 미만) 카테고리의 탐색 카드다.
        List<Map<String, Object>> rows = jdbc.queryForList("""
                SELECT f.position, f.slot, c.category_id FROM feed_impression f JOIN news_card c ON c.id = f.news_card_id
                WHERE f.feed_id = CAST(? AS uuid) ORDER BY f.position
                """, first.nextCursor());
        assertThat(rows).extracting(r -> r.get("position")).containsExactly(1, 2, 3, 4, 5, 6);
        Map<String, Object> fifth = rows.get(4);
        assertThat(fifth.get("slot")).isEqualTo("explore");
        assertThat(fifth.get("category_id")).isNotEqualTo(category.get("ai"));
    }

    @Test
    void signalQueriesReadNewTypesAndInteractionsCarryParamVersion() {
        interactionController.record(userId, new InteractionRequest(similar, "complete", null, null));
        interactionController.record(userId, new InteractionRequest(otherTopic, "skip", null, 1200));

        List<RecommendationRepository.ArticleSignals> signals =
                repository.findArticleSignals(userId, OffsetDateTime.now().minusDays(1), 3000);
        Map<Long, RecommendationRepository.ArticleSignals> byCard = signals.stream()
                .collect(java.util.stream.Collectors.toMap(RecommendationRepository.ArticleSignals::cardId, s -> s));
        assertThat(byCard.get(liked).kinds()).containsExactly("like");
        assertThat(byCard.get(similar).kinds()).containsExactly("complete");
        assertThat(byCard.get(otherTopic).kinds()).containsExactly("quick_skip");

        assertThat(jdbc.queryForList("SELECT DISTINCT param_version FROM user_interaction WHERE user_id = ? "
                + "AND type IN ('complete', 'skip')", String.class, userId)).containsExactly("v1");

        // 임베딩 조회와 카테고리 평균(pgvector avg)
        assertThat(repository.findEmbeddings(List.of(liked, noEmbedding))).containsOnlyKeys(liked);
        assertThat(repository.findCategoryCentroids(OffsetDateTime.now().minusDays(7)).get(category.get("ai")))
                .hasSize(1536);
    }

    private String slotOf(RecommendationService.FeedPage page, long cardId) {
        return jdbc.queryForObject("SELECT slot FROM feed_impression WHERE user_id = ? AND news_card_id = ?",
                String.class, userId, cardId);
    }

    private String feedIdOf(long cardId) {
        return jdbc.queryForObject("SELECT feed_id::text FROM feed_impression WHERE user_id = ? AND news_card_id = ?",
                String.class, userId, cardId);
    }

    private int categoryId(String code) {
        return jdbc.queryForObject("SELECT id FROM category WHERE code = ?", Integer.class, code);
    }

    private long card(String categoryCode, OffsetDateTime publishedAt, float[] embedding) {
        long id = jdbc.queryForObject("""
                INSERT INTO news_card (category_id, title, summary_line1, summary_line2, summary_line3, published_at)
                VALUES (?, 'rec test', 'l1', 'l2', 'l3', ?) RETURNING id
                """, Long.class, category.get(categoryCode), Timestamp.from(publishedAt.toInstant()));
        if (embedding != null) {
            jdbc.update("INSERT INTO news_card_embedding (news_card_id, model, embedding) VALUES (?, 'test', CAST(? AS vector))",
                    id, Vectors.format(embedding));
        }
        return id;
    }

    /** axis 방향 단위 벡터에 다음 축으로 noise 만큼 기울인 1536차원 벡터. */
    private static float[] axis(int axis, float noise) {
        float[] v = new float[1536];
        v[axis] = 1;
        v[axis + 2] = noise;
        return v;
    }
}
