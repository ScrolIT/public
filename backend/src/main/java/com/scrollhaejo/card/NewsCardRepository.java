package com.scrollhaejo.card;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface NewsCardRepository extends JpaRepository<NewsCard, Long> {

    @Query("select c from NewsCard c join fetch c.category where c.id = :id")
    Optional<NewsCard> findWithCategoryById(@Param("id") Long id);

    @Query("select c from NewsCard c join fetch c.category where c.id in :ids")
    List<NewsCard> findAllWithCategoryByIdIn(@Param("ids") Collection<Long> ids);

    /**
     * 개인화 피드 랭킹. [id, score] 를 score 내림차순으로 돌려준다.
     *
     * <p>score 는 "일 단위 최신성"을 기본값으로 두고 가감한다.
     * <ul>
     *   <li>is_promoted: +0.5일 부스트 (고정 노출 아님, ERD v2 결정)</li>
     *   <li>credibility_score: 0~1 을 최대 +0.5일로 환산 (값 없으면 중간값 0.5)</li>
     *   <li>관심 카테고리 가중치: ln(weight) 일. 기본 1.0 이면 0, 하드 필터가 아닌 소프트 부스트 [가정: P4]</li>
     *   <li>expires_at 지남: -1일 감점 (피드에서 빼지 않고 순위만 민다, ERD v2 결정)</li>
     * </ul>
     * 계수는 임시값이다. 랭킹 정책이 정해지면 여기만 고치면 된다.
     *
     * <p>keyset 페이지네이션: (score, id) 가 cursor 보다 작은 것만 가져온다 [가정: P1].
     */
    @Query(value = """
            WITH scored AS (
                SELECT c.id,
                       CAST(
                           EXTRACT(EPOCH FROM c.published_at) / 86400.0
                           + CASE WHEN c.is_promoted THEN 0.5 ELSE 0 END
                           + COALESCE(c.credibility_score, 0.5) * 0.5
                           + LN(GREATEST(COALESCE(p.weight, 1.0), 0.1))
                           - CASE WHEN c.expires_at IS NOT NULL AND c.expires_at < now() THEN 1.0 ELSE 0 END
                       AS double precision) AS score
                FROM news_card c
                LEFT JOIN user_category_pref p
                       ON p.category_id = c.category_id AND p.user_id = :userId
            )
            SELECT id, score
            FROM scored
            WHERE score < :cursorScore OR (score = :cursorScore AND id < :cursorId)
            ORDER BY score DESC, id DESC
            LIMIT :limit
            """, nativeQuery = true)
    List<Object[]> findRankedFeed(
            @Param("userId") Long userId,
            @Param("cursorScore") double cursorScore,
            @Param("cursorId") long cursorId,
            @Param("limit") int limit);
}
