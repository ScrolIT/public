package com.scrollhaejo.embedding;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.function.Supplier;
import lombok.extern.slf4j.Slf4j;

/**
 * 기사 임베딩 API 키를 캐시하며 제공한다.
 *
 * <p>키가 로드된 상태에서는 {@code refreshInterval} 마다 다시 읽고,
 * 비어 있거나 Terraform placeholder({@value #PLACEHOLDER})여서 쓸 수 없는 동안에는 {@code retryInterval} 마다 다시 시도한다.
 * SSM 호출이 실패하면 이전에 읽은 값을 유지한다.
 */
@Slf4j
public class EmbeddingApiKeyProvider implements AutoCloseable {

    static final String PLACEHOLDER = "unset";

    private final Supplier<String> source;
    private final AutoCloseable resource;
    private final Clock clock;
    private final Duration refreshInterval;
    private final Duration retryInterval;

    private String key;
    private Instant lastAttempt;

    public EmbeddingApiKeyProvider(Supplier<String> source, AutoCloseable resource, Clock clock,
                                   Duration refreshInterval, Duration retryInterval) {
        this.source = source;
        this.resource = resource;
        this.clock = clock;
        this.refreshInterval = refreshInterval;
        this.retryInterval = retryInterval;
    }

    /** 사용할 수 있는 API 키를 반환한다. 설정되지 않았거나 placeholder 이면 {@code null} 이다. */
    public synchronized String currentKey() {
        Instant now = clock.instant();
        if (lastAttempt == null) {
            refresh(now);
            return key;
        }
        Duration age = Duration.between(lastAttempt, now);
        if (age.compareTo(refreshInterval) >= 0 || (key == null && age.compareTo(retryInterval) >= 0)) {
            refresh(now);
        }
        return key;
    }

    private void refresh(Instant now) {
        lastAttempt = now;
        String value;
        try {
            value = source.get();
        } catch (RuntimeException e) {
            // 로그에 키 값이 노출되지 않도록 예외 정보만 남기고 이전 값은 그대로 둔다.
            log.warn("failed to read the embedding API key: {}", e.toString());
            return;
        }
        String next = usable(value) ? value.strip() : null;
        if (next == null && key != null) {
            log.warn("embedding API key is no longer set; backfill is paused");
        } else if (next != null && key == null) {
            log.info("embedding API key loaded");
        } else if (next != null && !next.equals(key)) {
            log.info("embedding API key changed");
        }
        key = next;
    }

    private static boolean usable(String value) {
        return value != null && !value.isBlank() && !PLACEHOLDER.equals(value.strip());
    }

    @Override
    public void close() throws Exception {
        if (resource != null) {
            resource.close();
        }
    }
}
