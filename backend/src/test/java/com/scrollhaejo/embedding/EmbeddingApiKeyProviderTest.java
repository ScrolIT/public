package com.scrollhaejo.embedding;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;

class EmbeddingApiKeyProviderTest {

    static final class MutableClock extends Clock {
        private Instant now = Instant.parse("2026-12-20T00:00:00Z");

        void advance(Duration d) {
            now = now.plus(d);
        }

        @Override
        public ZoneId getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return this;
        }

        @Override
        public Instant instant() {
            return now;
        }
    }

    @Test
    void returnsStrippedKeyAndTreatsBlankOrPlaceholderAsUnavailable() {
        AtomicReference<String> source = new AtomicReference<>("  sk-test-123  ");
        MutableClock clock = new MutableClock();
        EmbeddingApiKeyProvider provider = new EmbeddingApiKeyProvider(
                source::get, null, clock, Duration.ofMinutes(5), Duration.ofSeconds(30));

        assertThat(provider.currentKey()).isEqualTo("sk-test-123");

        source.set("unset");
        clock.advance(Duration.ofMinutes(5));
        assertThat(provider.currentKey()).isNull();

        source.set("   ");
        clock.advance(Duration.ofSeconds(30));
        assertThat(provider.currentKey()).isNull();
    }

    @Test
    void cachesUntilRefreshIntervalAndRetriesUnavailableAfterRetryInterval() {
        AtomicInteger calls = new AtomicInteger();
        AtomicReference<String> source = new AtomicReference<>(null);
        MutableClock clock = new MutableClock();
        EmbeddingApiKeyProvider provider = new EmbeddingApiKeyProvider(
                () -> {
                    calls.incrementAndGet();
                    return source.get();
                },
                null, clock, Duration.ofMinutes(5), Duration.ofSeconds(30));

        assertThat(provider.currentKey()).isNull();
        assertThat(calls.get()).isEqualTo(1);

        // Retry interval not elapsed yet: no extra call.
        clock.advance(Duration.ofSeconds(10));
        assertThat(provider.currentKey()).isNull();
        assertThat(calls.get()).isEqualTo(1);

        // Retry interval elapsed while unavailable: reloads.
        source.set("sk-loaded");
        clock.advance(Duration.ofSeconds(20));
        assertThat(provider.currentKey()).isEqualTo("sk-loaded");
        assertThat(calls.get()).isEqualTo(2);

        // Loaded key cached until refreshInterval.
        source.set("sk-rotated");
        clock.advance(Duration.ofMinutes(4));
        assertThat(provider.currentKey()).isEqualTo("sk-loaded");
        assertThat(calls.get()).isEqualTo(2);

        clock.advance(Duration.ofMinutes(1));
        assertThat(provider.currentKey()).isEqualTo("sk-rotated");
        assertThat(calls.get()).isEqualTo(3);
    }

    @Test
    void keepsPreviousKeyWhenSourceThrows() {
        AtomicReference<RuntimeException> failure = new AtomicReference<>(null);
        MutableClock clock = new MutableClock();
        EmbeddingApiKeyProvider provider = new EmbeddingApiKeyProvider(
                () -> {
                    RuntimeException ex = failure.get();
                    if (ex != null) {
                        throw ex;
                    }
                    return "sk-keep";
                },
                null, clock, Duration.ofMinutes(5), Duration.ofSeconds(30));

        assertThat(provider.currentKey()).isEqualTo("sk-keep");

        failure.set(new RuntimeException("SSM timeout"));
        clock.advance(Duration.ofMinutes(5));
        assertThat(provider.currentKey()).isEqualTo("sk-keep");
    }
}
