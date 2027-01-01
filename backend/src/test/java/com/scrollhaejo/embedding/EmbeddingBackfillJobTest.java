package com.scrollhaejo.embedding;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;

import java.time.Clock;
import java.time.Duration;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

class EmbeddingBackfillJobTest {

    @Test
    void vectorTextRoundTrip() {
        float[] v = {0.25f, -1.5f, 3f};
        assertThat(Vectors.parse(Vectors.format(v))).containsExactly(v);
    }

    @Test
    void embeddingTextJoinsTitleAndThreeLines() {
        assertThat(EmbeddingBackfillJob.embeddingText("제목", "1줄", "2줄", "3줄"))
                .isEqualTo("제목\n1줄\n2줄\n3줄");
    }

    @Test
    void runSkipsWhenApiKeyIsUnavailable() {
        EmbeddingProperties props = new EmbeddingProperties(
                null, null, "ap-northeast-2", "openai/text-embedding-3-small",
                "https://openrouter.ai/api/v1", 50, Duration.ofMinutes(1),
                Duration.ofMinutes(5), Duration.ofSeconds(30));
        EmbeddingApiKeyProvider provider = new EmbeddingApiKeyProvider(
                () -> null, null, Clock.systemUTC(), Duration.ofMinutes(5), Duration.ofSeconds(30));
        OpenAiEmbeddingClient client = mock(OpenAiEmbeddingClient.class);
        JdbcTemplate jdbc = mock(JdbcTemplate.class);

        EmbeddingBackfillJob job = new EmbeddingBackfillJob(props, provider, client, jdbc);
        job.run();

        verifyNoInteractions(client, jdbc);
        assertThat(provider.currentKey()).isNull();
    }
}
