package com.scrollhaejo.interaction;

import com.scrollhaejo.card.NewsCard;
import com.scrollhaejo.card.NewsCardRepository;
import com.scrollhaejo.common.error.ApiException;
import com.scrollhaejo.common.error.ErrorCode;
import com.scrollhaejo.common.web.IdResponse;
import com.scrollhaejo.recommendation.RecommendationParamService;
import com.scrollhaejo.user.UserRepository;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/interactions")
@RequiredArgsConstructor
public class InteractionController {

    private final UserInteractionRepository userInteractionRepository;
    private final NewsCardRepository newsCardRepository;
    private final UserRepository userRepository;
    private final RecommendationParamService recommendationParamService;

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    @Transactional
    public IdResponse record(@AuthenticationPrincipal Long userId, @Valid @RequestBody InteractionRequest request) {
        if (request.reasonCode() != null && !"dislike".equals(request.type())) {
            throw new ApiException(ErrorCode.INVALID_REASON_CODE);
        }
        NewsCard card = newsCardRepository.findById(request.newsCardId())
                .orElseThrow(() -> new ApiException(ErrorCode.CARD_NOT_FOUND));
        UserInteraction saved = userInteractionRepository.save(new UserInteraction(
                userRepository.getReferenceById(userId),
                card,
                request.type(),
                request.reasonCode(),
                request.dwellMs(),
                recommendationParamService.active().version()));
        return new IdResponse(saved.getId());
    }
}
