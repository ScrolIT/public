package com.scrollhaejo.engagement;

import java.util.Collection;
import java.util.List;
import org.springframework.data.domain.Limit;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface UserBookmarkRepository extends JpaRepository<UserBookmark, Long> {

    /** 이미 담겨 있으면 아무 일도 하지 않는다 (POST 멱등). */
    @Modifying
    @Query(value = """
            INSERT INTO user_bookmark (user_id, news_card_id) VALUES (:userId, :cardId)
            ON CONFLICT (user_id, news_card_id) DO NOTHING
            """, nativeQuery = true)
    int insertIgnore(@Param("userId") Long userId, @Param("cardId") Long cardId);

    @Modifying
    @Query("delete from UserBookmark b where b.user.id = :userId and b.newsCard.id = :cardId")
    int deleteByUserIdAndCardId(@Param("userId") Long userId, @Param("cardId") Long cardId);

    @Query("select b.newsCard.id from UserBookmark b where b.user.id = :userId and b.newsCard.id in :cardIds")
    List<Long> findBookmarkedCardIds(@Param("userId") Long userId, @Param("cardIds") Collection<Long> cardIds);

    /** 최근에 담은 순. cursor 는 마지막으로 내려준 북마크 id (첫 페이지는 Long.MAX_VALUE). */
    @Query("""
            select b from UserBookmark b join fetch b.newsCard c join fetch c.category
            where b.user.id = :userId and b.id < :cursorId
            order by b.id desc
            """)
    List<UserBookmark> findPage(@Param("userId") Long userId, @Param("cursorId") Long cursorId, Limit limit);
}
