package com.scrollhaejo.engagement;

import com.scrollhaejo.card.dto.CardSummaryResponse;
import com.scrollhaejo.common.web.CursorPageResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1")
@RequiredArgsConstructor
public class EngagementController {

    private final EngagementService engagementService;

    @PostMapping("/cards/{cardId}/like")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void like(@AuthenticationPrincipal Long userId, @PathVariable Long cardId) {
        engagementService.like(userId, cardId);
    }

    @DeleteMapping("/cards/{cardId}/like")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void unlike(@AuthenticationPrincipal Long userId, @PathVariable Long cardId) {
        engagementService.unlike(userId, cardId);
    }

    @PostMapping("/cards/{cardId}/bookmark")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void bookmark(@AuthenticationPrincipal Long userId, @PathVariable Long cardId) {
        engagementService.bookmark(userId, cardId);
    }

    @DeleteMapping("/cards/{cardId}/bookmark")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void unbookmark(@AuthenticationPrincipal Long userId, @PathVariable Long cardId) {
        engagementService.unbookmark(userId, cardId);
    }

    @GetMapping("/me/bookmarks")
    public CursorPageResponse<CardSummaryResponse> bookmarks(
            @AuthenticationPrincipal Long userId,
            @RequestParam(required = false) String cursor,
            @RequestParam(required = false) Integer size) {
        return engagementService.getBookmarks(userId, cursor, size);
    }
}
