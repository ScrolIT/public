package com.scrollhaejo.card;

import com.scrollhaejo.card.dto.CardDetailResponse;
import com.scrollhaejo.card.dto.CardSummaryResponse;
import com.scrollhaejo.card.dto.SourceResponse;
import com.scrollhaejo.common.error.ApiException;
import com.scrollhaejo.common.error.ErrorCode;
import com.scrollhaejo.common.web.CursorPageResponse;
import com.scrollhaejo.common.web.Cursors;
import com.scrollhaejo.common.web.Cursors.ScoreCursor;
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

    public CursorPageResponse<CardSummaryResponse> getFeed(Long userId, String cursor, Integer size) {
        ScoreCursor from = Cursors.decodeScore(cursor);
        int pageSize = Cursors.clampSize(size);

        // 다음 페이지 존재 여부를 알기 위해 하나 더 가져온다.
        List<Object[]> rows = newsCardRepository.findRankedFeed(userId, from.score(), from.id(), pageSize + 1);
        boolean hasNext = rows.size() > pageSize;
        if (hasNext) {
            rows = rows.subList(0, pageSize);
        }
        if (rows.isEmpty()) {
            return new CursorPageResponse<>(List.of(), null, false);
        }

        List<Long> ids = rows.stream().map(row -> ((Number) row[0]).longValue()).toList();
        Map<Long, NewsCard> byId = newsCardRepository.findAllWithCategoryByIdIn(ids).stream()
                .collect(Collectors.toMap(NewsCard::getId, Function.identity()));
        List<NewsCard> ordered = ids.stream().map(byId::get).toList();

        Object[] last = rows.get(rows.size() - 1);
        String nextCursor = hasNext
                ? Cursors.encodeScore(((Number) last[1]).doubleValue(), ((Number) last[0]).longValue())
                : null;
        return new CursorPageResponse<>(assembler.assemble(userId, ordered), nextCursor, hasNext);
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
