package com.scrollhaejo.feedback;

import com.scrollhaejo.card.NewsCard;
import com.scrollhaejo.card.NewsCardRepository;
import com.scrollhaejo.common.error.ApiException;
import com.scrollhaejo.common.error.ErrorCode;
import com.scrollhaejo.common.web.IdResponse;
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
@RequestMapping("/api/v1/feedback")
@RequiredArgsConstructor
public class FeedbackController {

    private final UserFeedbackRepository userFeedbackRepository;
    private final NewsCardRepository newsCardRepository;
    private final UserRepository userRepository;

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    @Transactional
    public IdResponse submit(@AuthenticationPrincipal Long userId, @Valid @RequestBody FeedbackRequest request) {
        NewsCard card = newsCardRepository.findById(request.newsCardId())
                .orElseThrow(() -> new ApiException(ErrorCode.CARD_NOT_FOUND));
        UserFeedback saved = userFeedbackRepository.save(new UserFeedback(
                userRepository.getReferenceById(userId),
                card,
                request.rating(),
                request.comment()));
        return new IdResponse(saved.getId());
    }
}
