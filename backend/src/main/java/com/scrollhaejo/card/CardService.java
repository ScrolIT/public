package com.scrollhaejo.card;

import com.scrollhaejo.card.dto.CardDetailResponse;
import com.scrollhaejo.card.dto.CardSummaryResponse;
import com.scrollhaejo.card.dto.SourceResponse;
import com.scrollhaejo.common.error.ApiException;
import com.scrollhaejo.common.error.ErrorCode;
import com.scrollhaejo.common.web.CursorPageResponse;
import com.scrollhaejo.common.web.Cursors;
import com.scrollhaejo.recommendation.RecommendationService;
import com.scrollhaejo.term.TermRepository;
import com.scrollhaejo.term.TermResponse;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.stream.Collectors;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@RequiredArgsConstructor
@Transactional(readOnly = true)
public class CardService {

    private final NewsCardRepository newsCardRepository;
    private final CardVariantRepository cardVariantRepository;
    private final NewsSourceLinkRepository newsSourceLinkRepository;
    private final TermRepository termRepository;
    private final CardSummaryAssembler assembler;
    private final RecommendationService recommendationService;

    /** 개인화 피드. 순서와 다음 페이지 cursor 는 {@link RecommendationService} 가 정한다. */
    @Transactional
    public CursorPageResponse<CardSummaryResponse> getFeed(Long userId, String cursor, Integer size) {
        RecommendationService.FeedPage page = recommendationService.nextPage(userId, cursor, Cursors.clampSize(size));
        if (page.cardIds().isEmpty()) {
            return new CursorPageResponse<>(List.of(), null, false);
        }
        Map<Long, NewsCard> byId = newsCardRepository.findAllWithCategoryByIdIn(page.cardIds()).stream()
                .collect(Collectors.toMap(NewsCard::getId, Function.identity()));
        List<NewsCard> ordered = page.cardIds().stream().map(byId::get).toList();
        return new CursorPageResponse<>(assembler.assemble(userId, ordered), page.nextCursor(), page.hasNext());
    }

    public CardDetailResponse getDetail(Long userId, Long cardId) {
        NewsCard card = newsCardRepository.findWithCategoryById(cardId)
                .orElseThrow(() -> new ApiException(ErrorCode.CARD_NOT_FOUND));
        CardSummaryResponse summary = assembler.assemble(userId, List.of(card)).get(0);

        // 도메인 코드 → 영향 한 줄 (ERD B4: 3개 도메인 관점 전부)
        Map<String, String> impacts = new LinkedHashMap<>();
        for (CardVariant variant : cardVariantRepository.findWithDomainByCardId(cardId)) {
            if (variant.getPerspective() != null) {
                impacts.put(variant.getUserDomain().getCode(), variant.getPerspective());
            }
        }
        List<SourceResponse> sources = newsSourceLinkRepository.findByNewsCardIdOrderByIdAsc(cardId).stream()
                .map(SourceResponse::from)
                .toList();
        List<TermResponse> terms = termRepository.findByCardId(cardId).stream()
                .map(TermResponse::from)
                .toList();
        return CardDetailResponse.of(summary, impacts, sources, terms);
    }
}
