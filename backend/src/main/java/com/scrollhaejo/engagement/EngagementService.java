package com.scrollhaejo.engagement;

import com.scrollhaejo.card.CardSummaryAssembler;
import com.scrollhaejo.card.NewsCard;
import com.scrollhaejo.card.NewsCardRepository;
import com.scrollhaejo.card.dto.CardSummaryResponse;
import com.scrollhaejo.common.error.ApiException;
import com.scrollhaejo.common.error.ErrorCode;
import com.scrollhaejo.common.web.CursorPageResponse;
import com.scrollhaejo.common.web.Cursors;
import java.util.List;
import lombok.RequiredArgsConstructor;
import org.springframework.data.domain.Limit;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** 좋아요 / 북마크 토글. POST·DELETE 모두 멱등이라 이미 같은 상태여도 204 를 준다. */
@Service
@RequiredArgsConstructor
@Transactional
public class EngagementService {

    private final NewsCardRepository newsCardRepository;
    private final UserLikeRepository userLikeRepository;
    private final UserBookmarkRepository userBookmarkRepository;
    private final CardSummaryAssembler assembler;

    public void like(Long userId, Long cardId) {
        requireCard(cardId);
        userLikeRepository.insertIgnore(userId, cardId);
    }

    public void unlike(Long userId, Long cardId) {
        requireCard(cardId);
        userLikeRepository.deleteByUserIdAndCardId(userId, cardId);
    }

    public void bookmark(Long userId, Long cardId) {
        requireCard(cardId);
        userBookmarkRepository.insertIgnore(userId, cardId);
    }

    public void unbookmark(Long userId, Long cardId) {
        requireCard(cardId);
        userBookmarkRepository.deleteByUserIdAndCardId(userId, cardId);
    }

    @Transactional(readOnly = true)
    public CursorPageResponse<CardSummaryResponse> getBookmarks(Long userId, String cursor, Integer size) {
        long cursorId = Cursors.decodeId(cursor);
        int pageSize = Cursors.clampSize(size);

        List<UserBookmark> page = userBookmarkRepository.findPage(userId, cursorId, Limit.of(pageSize + 1));
        boolean hasNext = page.size() > pageSize;
        if (hasNext) {
            page = page.subList(0, pageSize);
        }
        List<NewsCard> cards = page.stream().map(UserBookmark::getNewsCard).toList();
        String nextCursor = hasNext ? Cursors.encodeId(page.get(page.size() - 1).getId()) : null;
        return new CursorPageResponse<>(assembler.assemble(userId, cards), nextCursor, hasNext);
    }

    private void requireCard(Long cardId) {
        if (!newsCardRepository.existsById(cardId)) {
            throw new ApiException(ErrorCode.CARD_NOT_FOUND);
        }
    }
}
