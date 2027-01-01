package com.scrollhaejo.embedding;

import java.util.ArrayList;
import java.util.List;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/**
 * 임베딩이 없는 기사를 골라 채운다. 요약 저장 API(/internal/news)와 분리되어 있으므로
 * 파이프라인 메시지 형식이 바뀌지 않고, 외부 API 호출이 실패해도 다음 주기에 같은 기사를 다시 시도한다.
 *
 * <p>임베딩 입력은 "제목 + 핵심 3줄"(news_card.title, summary_line1~3)이다.
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class EmbeddingBackfillJob {

    private final EmbeddingProperties properties;
    private final EmbeddingApiKeyProvider apiKeyProvider;
    private final OpenAiEmbeddingClient client;
    private final JdbcTemplate jdbc;

    record Pending(long id, String text) {
    }

    @Scheduled(fixedDelayString = "${embedding.interval:1m}", initialDelayString = "30s")
    public void run() {
        String apiKey = apiKeyProvider.currentKey();
        if (apiKey == null) {
            return;
        }
        try {
            int filled = fillOnce(apiKey);
            if (filled > 0) {
                log.info("embedded {} news cards", filled);
            }
        } catch (RuntimeException e) {
            log.warn("embedding backfill failed, will retry next cycle: {}", e.getMessage());
        }
    }

    /** 최신 기사부터 batchSize 개를 채우고 채운 수를 돌려준다. */
    int fillOnce(String apiKey) {
        List<Pending> pending = jdbc.query("""
                        SELECT c.id, c.title, c.summary_line1, c.summary_line2, c.summary_line3
                        FROM news_card c
                        WHERE NOT EXISTS (SELECT 1 FROM news_card_embedding e WHERE e.news_card_id = c.id)
                        ORDER BY c.published_at DESC, c.id DESC
                        LIMIT ?
                        """,
                (rs, i) -> new Pending(rs.getLong(1), embeddingText(
                        rs.getString(2), rs.getString(3), rs.getString(4), rs.getString(5))),
                properties.batchSize());
        if (pending.isEmpty()) {
            return 0;
        }
        List<float[]> vectors = client.embed(pending.stream().map(Pending::text).toList(), apiKey);
        List<Object[]> rows = new ArrayList<>(pending.size());
        for (int i = 0; i < pending.size(); i++) {
            rows.add(new Object[] {pending.get(i).id(), properties.model(), Vectors.format(vectors.get(i))});
        }
        jdbc.batchUpdate("""
                INSERT INTO news_card_embedding (news_card_id, model, embedding)
                VALUES (?, ?, CAST(? AS vector))
                ON CONFLICT (news_card_id) DO NOTHING
                """, rows);
        return pending.size();
    }

    static String embeddingText(String title, String line1, String line2, String line3) {
        return String.join("\n", title, line1, line2, line3);
    }
}
