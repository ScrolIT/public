package com.scrollhaejo.card.dto;

import com.fasterxml.jackson.annotation.JsonProperty;
import com.scrollhaejo.term.TermResponse;
import java.time.Instant;
import java.util.List;
import java.util.Map;

/** 카드 상세 (api-spec 5장). 목록 필드 + impacts / sources / terms. */
public record CardDetailResponse(
        Long cardId,
        String category,
        String title,
        String imageUrl,
        List<String> summary,
        String verification,
        Instant publishedAt,
        long likeCount,
        @JsonProperty("isLiked") boolean isLiked,
        @JsonProperty("isBookmarked") boolean isBookmarked,
        Map<String, String> impacts,
        List<SourceResponse> sources,
        List<TermResponse> terms) {

    public static CardDetailResponse of(
            CardSummaryResponse summary,
            Map<String, String> impacts,
            List<SourceResponse> sources,
            List<TermResponse> terms) {
        return new CardDetailResponse(
                summary.cardId(),
                summary.category(),
                summary.title(),
                summary.imageUrl(),
                summary.summary(),
                summary.verification(),
                summary.publishedAt(),
                summary.likeCount(),
                summary.isLiked(),
                summary.isBookmarked(),
                impacts,
                sources,
                terms);
    }
}
