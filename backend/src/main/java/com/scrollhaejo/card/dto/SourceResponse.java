package com.scrollhaejo.card.dto;

import com.scrollhaejo.card.NewsSourceLink;

public record SourceResponse(
        Long id,
        String linkType,
        String sourceType,
        String title,
        String publisher,
        String url,
        String verifiedFact) {

    public static SourceResponse from(NewsSourceLink link) {
        return new SourceResponse(
                link.getId(),
                link.getLinkType(),
                link.getSourceType(),
                link.getTitle(),
                link.getPublisher(),
                link.getUrl(),
                link.getVerifiedFact());
    }
}
