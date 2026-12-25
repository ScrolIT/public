package com.scrollhaejo.embedding;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.scrollhaejo.card.CardService;
import com.scrollhaejo.card.dto.CardSummaryResponse;
import com.scrollhaejo.common.web.CursorPageResponse;
import com.scrollhaejo.interaction.InteractionController;
import com.scrollhaejo.interaction.InteractionRequest;
import java.sql.Timestamp;
import java.time.Clock;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.List;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.annotation.Transactional;

/**
 * Flyway V7 적용 결과, 복원된 피드/행동 로그, 임베딩 백필을 실제 DB(pgvector)에서 확인한다.
 */
@SpringBootTest
@Transactional
class EmbeddingIntegrationTest {

    @Autowired
    JdbcTemplate jdbc;
    @Autowired
    CardService cardService;
    @Autowired
    InteractionController interactionController;

    long userId;
    long newerCard;
    long olderCard;

    @BeforeEach
    void setUp() {
        int aiId = jdbc.queryForObject("SELECT id FROM category WHERE code = 'ai'", Integer.class);
        userId = jdbc.queryForObject("""
                INSERT INTO users (email, nickname, user_domain_id)
                VALUES (?, 'emb-test', (SELECT id FROM user_domain WHERE code = 'developer'))
                RETURNING id
                """, Long.class, "emb-" + System.nanoTime() + "@test.local");
        OffsetDateTime now = OffsetDateTime.now();
        newerCard = insertCard(aiId, "최신 기사", now.plusMinutes(5));
        olderCard = insertCard(aiId, "이전 기사", now.plusMinutes(4));
    }

    @Test
    void v7DropsRecommendationRankingTablesAndKeepsEmbeddingTable() {
        assertThat(jdbc.queryForObject("SELECT to_regclass('news_card_embedding')", String.class))
                .isEqualTo("news_card_embedding");
        assertThat(jdbc.queryForObject("SELECT to_regclass('feed_impression')", String.class)).isNull();
        assertThat(jdbc.queryForObject("SELECT to_regclass('recommendation_param_set')", String.class)).isNull();
        Integer paramVersionCols = jdbc.queryForObject("""
                SELECT count(*) FROM information_schema.columns
                WHERE table_name = 'user_interaction' AND column_name = 'param_version'
                """, Integer.class);
        assertThat(paramVersionCols).isZero();
    }

    @Test
    void feedPaginatesWithScoreCursorAndRecordsInteractions() {
        CursorPageResponse<CardSummaryResponse> first = cardService.getFeed(userId, null, 1);
        assertThat(first.items()).hasSize(1);
        assertThat(first.items().get(0).cardId()).isEqualTo(newerCard);
        assertThat(first.hasNext()).isTrue();
        assertThat(first.nextCursor()).isNotBlank();

        CursorPageResponse<CardSummaryResponse> second = cardService.getFeed(userId, first.nextCursor(), 1);
        assertThat(second.items()).hasSize(1);
        assertThat(second.items().get(0).cardId()).isEqualTo(olderCard);

        interactionController.record(userId, new InteractionRequest(newerCard, "view", null, null));
        interactionController.record(userId, new InteractionRequest(newerCard, "skip", null, 1200));
        Integer recorded = jdbc.queryForObject(
                "SELECT count(*) FROM user_interaction WHERE user_id = ? AND news_card_id = ?",
                Integer.class, userId, newerCard);
        assertThat(recorded).isEqualTo(2);
    }

    @Test
    void backfillInsertsMissingEmbeddingsAndSkipsExistingOnes() {
        // 기존 로컬/테스트 DB 카드가 끼어들지 않도록 현재 테스트 카드 2건을 제외한 임베딩을 임시로 채운다.
        float[] vec = new float[1536];
        vec[0] = 1.0f;
        jdbc.update("""
                INSERT INTO news_card_embedding (news_card_id, model, embedding)
                SELECT id, 'preexisting', CAST(? AS vector) FROM news_card WHERE id NOT IN (?, ?)
                ON CONFLICT (news_card_id) DO NOTHING
                """, Vectors.format(vec), newerCard, olderCard);

        EmbeddingProperties props = new EmbeddingProperties(
                "sk-test", null, "ap-northeast-2", "openai/text-embedding-3-small",
                "https://openrouter.ai/api/v1", 10, Duration.ofMinutes(1),
                Duration.ofMinutes(5), Duration.ofSeconds(30));
        EmbeddingApiKeyProvider provider = new EmbeddingApiKeyProvider(
                () -> "sk-test", null, Clock.systemUTC(), Duration.ofMinutes(5), Duration.ofSeconds(30));
        OpenAiEmbeddingClient client = mock(OpenAiEmbeddingClient.class);
        when(client.embed(anyList(), eq("sk-test"))).thenReturn(List.of(vec, vec));

        EmbeddingBackfillJob job = new EmbeddingBackfillJob(props, provider, client, jdbc);
        assertThat(job.fillOnce("sk-test")).isEqualTo(2);
        assertThat(job.fillOnce("sk-test")).isZero();

        String savedModel = jdbc.queryForObject(
                "SELECT model FROM news_card_embedding WHERE news_card_id = ?", String.class, newerCard);
        assertThat(savedModel).isEqualTo("openai/text-embedding-3-small");
    }

    private long insertCard(int categoryId, String title, OffsetDateTime publishedAt) {
        return jdbc.queryForObject("""
                INSERT INTO news_card (category_id, title, summary_line1, summary_line2, summary_line3, published_at)
                VALUES (?, ?, 'l1', 'l2', 'l3', ?) RETURNING id
                """, Long.class, categoryId, title, Timestamp.from(publishedAt.toInstant()));
    }
}
