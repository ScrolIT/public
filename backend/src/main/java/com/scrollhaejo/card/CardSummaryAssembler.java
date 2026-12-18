package com.scrollhaejo.card;

import com.scrollhaejo.card.dto.CardSummaryResponse;
import com.scrollhaejo.common.error.ApiException;
import com.scrollhaejo.common.error.ErrorCode;
import com.scrollhaejo.engagement.UserBookmarkRepository;
import com.scrollhaejo.engagement.UserLikeRepository;
import com.scrollhaejo.user.UserRepository;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.stream.Collectors;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

/**
 * 카드 목록 응답 조립. 피드 / 보관함 / 상세가 같은 규칙을 쓰도록 한곳에 모았다.
 * 카드 수와 무관하게 쿼리 수가 고정되도록 좋아요 수, 내 좋아요/북마크 여부, 변종 요약을 한 번에 가져온다.
 */
@Component
@RequiredArgsConstructor
public class CardSummaryAssembler {

    private final UserRepository userRepository;
    private final CardVariantRepository cardVariantRepository;
    private final UserLikeRepository userLikeRepository;
    private final UserBookmarkRepository userBookmarkRepository;

    /** cards 는 category 가 join fetch 된 상태여야 하고, 응답 순서는 cards 순서를 따른다. */
    public List<CardSummaryResponse> assemble(Long userId, List<NewsCard> cards) {
        if (cards.isEmpty()) {
            return List.of();
        }
        Integer domainId = userRepository.findById(userId)
                .orElseThrow(() -> new ApiException(ErrorCode.USER_NOT_FOUND))
                .getUserDomain()
                .getId();
        List<Long> cardIds = cards.stream().map(NewsCard::getId).toList();

        Map<Long, List<CardVariant>> variantsByCard = cardVariantRepository.findByNewsCardIdIn(cardIds).stream()
                .collect(Collectors.groupingBy(v -> v.getNewsCard().getId()));
        Map<Long, Long> likeCounts = new HashMap<>();
        for (Object[] row : userLikeRepository.countByCardIds(cardIds)) {
            likeCounts.put((Long) row[0], (Long) row[1]);
        }
        Set<Long> liked = new HashSet<>(userLikeRepository.findLikedCardIds(userId, cardIds));
        Set<Long> bookmarked = new HashSet<>(userBookmarkRepository.findBookmarkedCardIds(userId, cardIds));

        return cards.stream()
                .map(card -> new CardSummaryResponse(
                        card.getId(),
                        card.getCategory().getCode(),
                        card.getTitle(),
                        card.getThumbnailUrl(),
                        pickSummary(card, variantsByCard.getOrDefault(card.getId(), List.of()), domainId),
                        card.verificationBadge(),
                        card.getPublishedAt().toInstant(),
                        likeCounts.getOrDefault(card.getId(), 0L),
                        liked.contains(card.getId()),
                        bookmarked.contains(card.getId())))
                .toList();
    }

    /** 내 도메인 변종 → is_default 변종 → NEWS_CARD 기본 요약 순으로 폴백한다. */
    private static List<String> pickSummary(NewsCard card, List<CardVariant> variants, Integer domainId) {
        return variants.stream()
                .filter(v -> Objects.equals(v.getUserDomain().getId(), domainId))
                .findFirst()
                .or(() -> variants.stream().filter(CardVariant::isDefaultVariant).findFirst())
                .map(CardVariant::summary)
                .orElseGet(card::defaultSummary);
    }
}
