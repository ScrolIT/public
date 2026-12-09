package com.scrollhaejo.engagement;

import java.util.Collection;
import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface UserLikeRepository extends JpaRepository<UserLike, Long> {

    /** 이미 눌려 있으면 아무 일도 하지 않는다 (POST 멱등). */
    @Modifying
    @Query(value = """
            INSERT INTO user_like (user_id, news_card_id) VALUES (:userId, :cardId)
            ON CONFLICT (user_id, news_card_id) DO NOTHING
            """, nativeQuery = true)
    int insertIgnore(@Param("userId") Long userId, @Param("cardId") Long cardId);

    @Modifying
    @Query("delete from UserLike l where l.user.id = :userId and l.newsCard.id = :cardId")
    int deleteByUserIdAndCardId(@Param("userId") Long userId, @Param("cardId") Long cardId);

    /** [cardId, count] 쌍 */
    @Query("select l.newsCard.id, count(l) from UserLike l where l.newsCard.id in :cardIds group by l.newsCard.id")
    List<Object[]> countByCardIds(@Param("cardIds") Collection<Long> cardIds);

    @Query("select l.newsCard.id from UserLike l where l.user.id = :userId and l.newsCard.id in :cardIds")
    List<Long> findLikedCardIds(@Param("userId") Long userId, @Param("cardIds") Collection<Long> cardIds);
}
