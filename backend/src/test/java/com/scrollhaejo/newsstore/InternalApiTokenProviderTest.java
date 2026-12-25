package com.scrollhaejo.newsstore;

import static org.assertj.core.api.Assertions.assertThat;

import com.scrollhaejo.newsstore.InternalApiTokenProvider.Check;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;

class InternalApiTokenProviderTest {

    private final MutableClock clock = new MutableClock();
    private final AtomicReference<String> stored = new AtomicReference<>("secret");
    private final AtomicInteger reads = new AtomicInteger();
    private final InternalApiTokenProvider provider = new InternalApiTokenProvider(() -> {
        reads.incrementAndGet();
        String value = stored.get();
        if (value == null) {
            throw new IllegalStateException("ssm down");
        }
        return value;
    }, null, clock, Duration.ofMinutes(5), Duration.ofSeconds(30));

    @Test
    void acceptsMatchingTokenAndCachesIt() {
        assertThat(provider.check("secret")).isEqualTo(Check.OK);
        assertThat(provider.check("secret")).isEqualTo(Check.OK);
        assertThat(reads).hasValue(1);
    }

    @Test
    void rejectsWrongOrMissingToken() {
        assertThat(provider.check("wrong")).isEqualTo(Check.MISMATCH);
        assertThat(provider.check(null)).isEqualTo(Check.MISMATCH);
        assertThat(provider.check("  ")).isEqualTo(Check.MISMATCH);
    }

    @Test
    void placeholderMeansUnavailable() {
        stored.set(InternalApiTokenProvider.PLACEHOLDER);
        assertThat(provider.isReady()).isFalse();
        assertThat(provider.check("unset")).isEqualTo(Check.UNAVAILABLE);
    }

    @Test
    void picksUpRotatedTokenAfterRetryInterval() {
        assertThat(provider.check("secret")).isEqualTo(Check.OK);
        stored.set("rotated");

        // 직전에 읽었으므로 바로 다시 읽지 않는다.
        assertThat(provider.check("rotated")).isEqualTo(Check.MISMATCH);
        assertThat(reads).hasValue(1);

        clock.advance(Duration.ofSeconds(31));
        assertThat(provider.check("rotated")).isEqualTo(Check.OK);
        assertThat(provider.check("secret")).isEqualTo(Check.MISMATCH);
    }

    @Test
    void refreshesPeriodicallyEvenWithoutMismatch() {
        assertThat(provider.check("secret")).isEqualTo(Check.OK);
        stored.set("unset");
        clock.advance(Duration.ofMinutes(5));
        assertThat(provider.isReady()).isFalse();
    }

    @Test
    void retriesWhileUnavailable() {
        stored.set("unset");
        assertThat(provider.isReady()).isFalse();
        stored.set("secret");
        assertThat(provider.isReady()).isFalse();
        clock.advance(Duration.ofSeconds(30));
        assertThat(provider.isReady()).isTrue();
    }

    @Test
    void keepsPreviousTokenWhenReadFails() {
        assertThat(provider.isReady()).isTrue();
        stored.set(null);
        clock.advance(Duration.ofMinutes(6));
        assertThat(provider.check("secret")).isEqualTo(Check.OK);
        assertThat(reads).hasValue(2);
    }

    private static final class MutableClock extends Clock {
        private Instant now = Instant.parse("2026-11-02T00:00:00Z");

        void advance(Duration d) {
            now = now.plus(d);
        }

        @Override
        public ZoneOffset getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(java.time.ZoneId zone) {
            return this;
        }

        @Override
        public Instant instant() {
            return now;
        }
    }
}
