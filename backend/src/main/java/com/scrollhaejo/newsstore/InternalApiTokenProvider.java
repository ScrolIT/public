package com.scrollhaejo.newsstore;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.function.Supplier;
import lombok.extern.slf4j.Slf4j;

/**
 * 내부 API 공유 토큰을 들고 있다가 요청 헤더와 비교한다.
 *
 * <p>토큰은 SSM 파라미터에서 읽어 {@code refreshInterval} 동안 캐시한다. 요청 토큰이 캐시와 다르면
 * 토큰이 막 바뀌었을 수 있으므로 {@code retryInterval} 이 지났을 때만 한 번 더 읽고 비교한다.
 * 저장 Lambda 도 같은 파라미터를 읽고, 401 을 받으면 다시 읽으므로 양쪽이 결국 같은 값으로 맞춰진다.
 *
 * <p>값이 비었거나 Terraform 이 넣은 placeholder({@value #PLACEHOLDER})면 토큰이 없는 것으로 본다.
 * 그동안 내부 API 는 503, 헬스 체크({@code /api/health/news-store})도 503 을 준다.
 * SSM 을 읽다 실패하면 이전에 읽은 값을 그대로 쓴다.
 */
@Slf4j
public class InternalApiTokenProvider implements AutoCloseable {

    /** infra/dev/news_store.tf 가 파라미터를 만들 때 넣는 값. 진짜 토큰은 put-internal-api-token.sh 가 쓴다. */
    static final String PLACEHOLDER = "unset";

    public enum Check { OK, MISMATCH, UNAVAILABLE }

    private final Supplier<String> source;
    private final AutoCloseable resource;
    private final Clock clock;
    private final Duration refreshInterval;
    private final Duration retryInterval;

    private String token;
    private Instant lastAttempt;

    /**
     * @param source   토큰 원본 값을 돌려준다. 예외를 던지면 읽기 실패로 본다
     * @param resource 종료할 때 닫을 자원(SSM 클라이언트). 없으면 null
     */
    public InternalApiTokenProvider(Supplier<String> source, AutoCloseable resource, Clock clock,
                                    Duration refreshInterval, Duration retryInterval) {
        this.source = source;
        this.resource = resource;
        this.clock = clock;
        this.refreshInterval = refreshInterval;
        this.retryInterval = retryInterval;
    }

    /** 쓸 수 있는 토큰을 갖고 있는지. 헬스 체크용. */
    public boolean isReady() {
        return currentToken(false) != null;
    }

    public Check check(String presented) {
        if (presented == null || presented.isBlank()) {
            // 헤더가 아예 없는 요청으로는 SSM 을 다시 읽지 않는다.
            return currentToken(false) == null ? Check.UNAVAILABLE : Check.MISMATCH;
        }
        String expected = currentToken(false);
        if (expected != null && matches(expected, presented)) {
            return Check.OK;
        }
        expected = currentToken(true);
        if (expected == null) {
            return Check.UNAVAILABLE;
        }
        return matches(expected, presented) ? Check.OK : Check.MISMATCH;
    }

    /**
     * @param eager true 면 retryInterval 만 지나도 다시 읽는다. 토큰이 없는 동안에도 retryInterval 마다 다시 읽는다
     */
    private synchronized String currentToken(boolean eager) {
        Instant now = clock.instant();
        if (lastAttempt == null) {
            refresh(now);
            return token;
        }
        Duration age = Duration.between(lastAttempt, now);
        boolean retryDue = age.compareTo(retryInterval) >= 0;
        if (age.compareTo(refreshInterval) >= 0 || (retryDue && (eager || token == null))) {
            refresh(now);
        }
        return token;
    }

    private void refresh(Instant now) {
        lastAttempt = now;
        String value;
        try {
            value = source.get();
        } catch (RuntimeException e) {
            // 메시지에 토큰 값이 들어가지 않는다. 이전 값은 그대로 둔다.
            log.warn("failed to read the internal API token: {}", e.toString());
            return;
        }
        String next = usable(value) ? value.strip() : null;
        if (next == null && token != null) {
            log.warn("internal API token is no longer set; the internal API is now unavailable");
        } else if (next != null && token == null) {
            log.info("internal API token loaded");
        } else if (next != null && !next.equals(token)) {
            log.info("internal API token changed");
        }
        token = next;
    }

    private static boolean usable(String value) {
        return value != null && !value.isBlank() && !PLACEHOLDER.equals(value.strip());
    }

    /** 비교 시간으로 토큰을 추측하지 못하도록 길이 외에는 상수 시간으로 비교한다. */
    private static boolean matches(String expected, String presented) {
        return MessageDigest.isEqual(
                expected.getBytes(StandardCharsets.UTF_8), presented.strip().getBytes(StandardCharsets.UTF_8));
    }

    @Override
    public void close() throws Exception {
        if (resource != null) {
            resource.close();
        }
    }
}
