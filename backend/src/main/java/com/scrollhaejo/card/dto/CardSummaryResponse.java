package com.scrollhaejo.card.dto;

import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.Instant;
import java.util.List;

/** 피드 / 보관함 목록의 카드 한 장 (api-spec 4장). */
public record CardSummaryResponse(
        Long cardId,
        String category,
        String title,
        String imageUrl,
        List<String> summary,
        String verification,
        Instant publishedAt,
        long likeCount,
        @JsonProperty("isLiked") boolean isLiked,
        @JsonProperty("isBookmarked") boolean isBookmarked) {
}
