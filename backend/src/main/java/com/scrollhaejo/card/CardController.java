package com.scrollhaejo.card;

import com.scrollhaejo.card.dto.CardDetailResponse;
import com.scrollhaejo.card.dto.CardSummaryResponse;
import com.scrollhaejo.common.web.CursorPageResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1")
@RequiredArgsConstructor
public class CardController {

    private final CardService cardService;

    @GetMapping("/feed")
    public CursorPageResponse<CardSummaryResponse> feed(
            @AuthenticationPrincipal Long userId,
            @RequestParam(required = false) String cursor,
            @RequestParam(required = false) Integer size) {
        return cardService.getFeed(userId, cursor, size);
    }

    @GetMapping("/cards/{cardId}")
    public CardDetailResponse detail(@AuthenticationPrincipal Long userId, @PathVariable Long cardId) {
        return cardService.getDetail(userId, cardId);
    }
}
