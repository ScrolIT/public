package com.scrollhaejo.common.web;

import com.scrollhaejo.common.error.ApiException;
import com.scrollhaejo.common.error.ErrorCode;
import java.nio.charset.StandardCharsets;
import java.util.Base64;

/**
 * 서버 발급 opaque cursor (api-spec 4장 P1). 클라이언트는 내용을 해석하지 않고 그대로 돌려보낸다.
 * 보관함은 "id" 를 base64url 로 감싼다. 피드 cursor 는 피드 id(UUID)다(RecommendationService).
 * "score:id" 형식은 지금 쓰는 곳이 없다.
 */
public final class Cursors {

    public static final int DEFAULT_SIZE = 20;
    public static final int MAX_SIZE = 50;

    private Cursors() {
    }

    public record ScoreCursor(double score, long id) {
        /** 첫 페이지: 모든 카드가 이 값보다 작다. */
        public static final ScoreCursor START = new ScoreCursor(Double.MAX_VALUE, Long.MAX_VALUE);
    }

    public static int clampSize(Integer size) {
        if (size == null) {
            return DEFAULT_SIZE;
        }
        return Math.max(1, Math.min(size, MAX_SIZE));
    }

    public static String encodeScore(double score, long id) {
        return encode(score + ":" + id);
    }

    public static ScoreCursor decodeScore(String cursor) {
        if (cursor == null || cursor.isBlank()) {
            return ScoreCursor.START;
        }
        String[] parts = decode(cursor).split(":");
        if (parts.length != 2) {
            throw new ApiException(ErrorCode.INVALID_CURSOR);
        }
        try {
            return new ScoreCursor(Double.parseDouble(parts[0]), Long.parseLong(parts[1]));
        } catch (NumberFormatException e) {
            throw new ApiException(ErrorCode.INVALID_CURSOR);
        }
    }

    public static String encodeId(long id) {
        return encode(Long.toString(id));
    }

    public static long decodeId(String cursor) {
        if (cursor == null || cursor.isBlank()) {
            return Long.MAX_VALUE;
        }
        try {
            return Long.parseLong(decode(cursor));
        } catch (NumberFormatException e) {
            throw new ApiException(ErrorCode.INVALID_CURSOR);
        }
    }

    private static String encode(String raw) {
        return Base64.getUrlEncoder().withoutPadding().encodeToString(raw.getBytes(StandardCharsets.UTF_8));
    }

    private static String decode(String cursor) {
        try {
            return new String(Base64.getUrlDecoder().decode(cursor), StandardCharsets.UTF_8);
        } catch (IllegalArgumentException e) {
            throw new ApiException(ErrorCode.INVALID_CURSOR);
        }
    }
}
