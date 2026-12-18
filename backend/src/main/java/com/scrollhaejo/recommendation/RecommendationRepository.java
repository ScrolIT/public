package com.scrollhaejo.recommendation;

import java.sql.Array;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

/**
 * 추천에 쓰는 네이티브 쿼리. vector 타입은 텍스트("[...]")로 주고받는다.
 *
 * <p>후보 쿼리는 모두 "본 기사"(그 사용자의 user_interaction 행이 하나라도 있는 기사)와
 * 같은 feed_id 로 이미 노출한 기사를 뺀다.
 */
@Repository
@RequiredArgsConstructor
public class RecommendationRepository {

    /** 본 기사와 이번 피드에서 이미 노출한 기사를 빼는 조건. 파라미터는 (userId, feedId). */
    private static final String NOT_SEEN = """
            NOT EXISTS (SELECT 1 FROM user_interaction i WHERE i.user_id = ? AND i.news_card_id = c.id)
            AND NOT EXISTS (SELECT 1 FROM feed_impression f WHERE f.feed_id = ? AND f.news_card_id = c.id)
            """;

    private final JdbcTemplate jdbc;

    /** 한 사용자가 한 기사에 남긴 신호 종류(중복 제거)와 마지막 신호 시각. */
    public record ArticleSignals(long cardId, int categoryId, Set<String> kinds, OffsetDateTime lastAt) {
    }

    /** 후보 기사. embedding 은 아직 채워지지 않았으면 null 이다. */
    public record CandidateRow(long id, int categoryId, OffsetDateTime publishedAt, float[] embedding) {
    }

    /**
     * since 이후의 신호를 기사별로 모은다. 신호 종류 이름은 {@link RecommendationParams#signals()} 의 키와 같다.
     * skip 은 dwell_ms 가 quickSkipMs 보다 작을 때만 quick_skip 으로 센다.
     */
    public List<ArticleSignals> findArticleSignals(long userId, OffsetDateTime since, int quickSkipMs) {
        String sql = """
                WITH ev AS (
                    SELECT news_card_id, 'like' AS kind, created_at
                    FROM user_like WHERE user_id = ? AND created_at >= ?
                    UNION ALL
                    SELECT news_card_id, 'bookmark', created_at
                    FROM user_bookmark WHERE user_id = ? AND created_at >= ?
                    UNION ALL
                    SELECT news_card_id, CASE WHEN type = 'skip' THEN 'quick_skip' ELSE type END, created_at
                    FROM user_interaction
                    WHERE user_id = ? AND created_at >= ?
                      AND (type IN ('share', 'complete', 'term_open', 'source_open', 'dislike')
                           OR (type = 'skip' AND dwell_ms < ?))
                )
                SELECT ev.news_card_id, c.category_id, array_agg(DISTINCT ev.kind), max(ev.created_at)
                FROM ev JOIN news_card c ON c.id = ev.news_card_id
                GROUP BY ev.news_card_id, c.category_id
                """;
        Timestamp ts = Timestamp.from(since.toInstant());
        return jdbc.query(sql, (rs, i) -> new ArticleSignals(
                        rs.getLong(1),
                        rs.getInt(2),
                        new HashSet<>(Arrays.asList(strings(rs.getArray(3)))),
                        rs.getObject(4, OffsetDateTime.class)),
                userId, ts, userId, ts, userId, ts, quickSkipMs);
    }

    public Map<Long, float[]> findEmbeddings(Collection<Long> cardIds) {
        Map<Long, float[]> result = new HashMap<>();
        if (cardIds.isEmpty()) {
            return result;
        }
        jdbc.query("SELECT news_card_id, embedding::text FROM news_card_embedding WHERE news_card_id = ANY(?)",
                rs -> {
                    result.put(rs.getLong(1), Vectors.parse(rs.getString(2)));
                },
                (Object) cardIds.toArray(Long[]::new));
        return result;
    }

    /** 카테고리별 최근 기사 임베딩 평균. 긍정 기사가 없는 카테고리의 관심 벡터로 쓴다. */
    public Map<Integer, float[]> findCategoryCentroids(OffsetDateTime since) {
        Map<Integer, float[]> result = new HashMap<>();
        jdbc.query("""
                        SELECT c.category_id, avg(e.embedding)::text
                        FROM news_card_embedding e JOIN news_card c ON c.id = e.news_card_id
                        WHERE c.published_at >= ?
                        GROUP BY c.category_id
                        """,
                rs -> {
                    result.put(rs.getInt(1), Vectors.parse(rs.getString(2)));
                },
                Timestamp.from(since.toInstant()));
        return result;
    }

    public List<Integer> findAllCategoryIds() {
        return jdbc.queryForList("SELECT id FROM category ORDER BY id", Integer.class);
    }

    /** 온보딩·프로필에서 저장한 카테고리 가중치. */
    public Map<Integer, Double> findStoredWeights(long userId) {
        Map<Integer, Double> result = new HashMap<>();
        jdbc.query("SELECT category_id, weight FROM user_category_pref WHERE user_id = ?",
                rs -> {
                    result.put(rs.getInt(1), rs.getDouble(2));
                },
                userId);
        return result;
    }

    /**
     * 관심 벡터와 코사인 거리가 가까운 기사 k 개. publishedSince 이후 기사만 본다.
     * HNSW 는 WHERE 조건을 인덱스 탐색 뒤에 거르므로, 결과가 k 개보다 모자라지 않게
     * iterative scan 을 켠다(pgvector 0.8+, 트랜잭션 안에서만 유효).
     */
    public List<CandidateRow> findNearest(float[] interest, int k, OffsetDateTime publishedSince,
                                          long userId, UUID feedId) {
        jdbc.execute("SET LOCAL hnsw.iterative_scan = relaxed_order");
        String sql = """
                SELECT c.id, c.category_id, c.published_at, e.embedding::text
                FROM news_card_embedding e JOIN news_card c ON c.id = e.news_card_id
                WHERE c.published_at >= ? AND
                """ + NOT_SEEN + """
                ORDER BY e.embedding <=> CAST(? AS vector)
                LIMIT ?
                """;
        return jdbc.query(sql, RecommendationRepository::candidate,
                Timestamp.from(publishedSince.toInstant()), userId, feedId, Vectors.format(interest), k);
    }

    /**
     * 최신 기사. 임베딩이 아직 없는 기사와 후보 범위(t_max)를 넘긴 기사로 피드를 채울 때 쓴다.
     */
    public List<CandidateRow> findLatest(int limit, long userId, UUID feedId) {
        String sql = """
                SELECT c.id, c.category_id, c.published_at, e.embedding::text
                FROM news_card c LEFT JOIN news_card_embedding e ON e.news_card_id = c.id
                WHERE
                """ + NOT_SEEN + """
                ORDER BY c.published_at DESC, c.id DESC
                LIMIT ?
                """;
        return jdbc.query(sql, RecommendationRepository::candidate, userId, feedId, limit);
    }

    /**
     * 탐색 슬롯 후보: 주어진 카테고리의 후보 범위 안 기사를 최근 popularSince 이후 받은
     * 긍정 신호(좋아요·저장·공유·완독, 모든 사용자) 수 순으로. 신호가 없으면 최신순이다.
     */
    public List<CandidateRow> findPopular(Collection<Integer> categoryIds, OffsetDateTime publishedSince,
                                          OffsetDateTime popularSince, int limit, long userId, UUID feedId) {
        if (categoryIds.isEmpty()) {
            return List.of();
        }
        String sql = """
                WITH pop AS (
                    SELECT news_card_id FROM user_like WHERE created_at >= ?
                    UNION ALL
                    SELECT news_card_id FROM user_bookmark WHERE created_at >= ?
                    UNION ALL
                    SELECT news_card_id FROM user_interaction
                    WHERE created_at >= ? AND type IN ('share', 'complete')
                )
                SELECT c.id, c.category_id, c.published_at, NULL
                FROM news_card c LEFT JOIN pop p ON p.news_card_id = c.id
                WHERE c.category_id = ANY(?) AND c.published_at >= ? AND
                """ + NOT_SEEN + """
                GROUP BY c.id
                ORDER BY count(p.news_card_id) DESC, c.published_at DESC, c.id DESC
                LIMIT ?
                """;
        Timestamp pop = Timestamp.from(popularSince.toInstant());
        return jdbc.query(sql, RecommendationRepository::candidate,
                pop, pop, pop, categoryIds.toArray(Integer[]::new), Timestamp.from(publishedSince.toInstant()),
                userId, feedId, limit);
    }

    public int countImpressions(UUID feedId) {
        Integer n = jdbc.queryForObject("SELECT count(*) FROM feed_impression WHERE feed_id = ?", Integer.class, feedId);
        return n == null ? 0 : n;
    }

    public void insertImpressions(UUID feedId, long userId, String paramVersion, List<FeedRanker.Item> items,
                                  int firstPosition) {
        List<Object[]> rows = new ArrayList<>(items.size());
        for (int i = 0; i < items.size(); i++) {
            FeedRanker.Item item = items.get(i);
            rows.add(new Object[] {feedId, userId, item.cardId(), paramVersion, firstPosition + i,
                    item.slot().code(), item.score()});
        }
        jdbc.batchUpdate("""
                INSERT INTO feed_impression (feed_id, user_id, news_card_id, param_version, position, slot, score)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """, rows);
    }

    private static CandidateRow candidate(ResultSet rs, int rowNum) throws SQLException {
        String embedding = rs.getString(4);
        OffsetDateTime published = rs.getObject(3, OffsetDateTime.class);
        return new CandidateRow(rs.getLong(1), rs.getInt(2), published.withOffsetSameInstant(ZoneOffset.UTC),
                embedding == null ? null : Vectors.parse(embedding));
    }

    private static String[] strings(Array array) throws SQLException {
        return (String[]) array.getArray();
    }
}
