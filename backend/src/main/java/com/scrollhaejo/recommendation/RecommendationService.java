package com.scrollhaejo.recommendation;

import com.scrollhaejo.common.error.ApiException;
import com.scrollhaejo.common.error.ErrorCode;
import com.scrollhaejo.recommendation.RecommendationRepository.ArticleSignals;
import com.scrollhaejo.recommendation.RecommendationRepository.CandidateRow;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * 개인화 피드 (docs/recommendation-design.md).
 *
 * <ol>
 *   <li>신호 로그로 관심 모델(카테고리 가중치, 긍정 기사, 카테고리별 관심 벡터)을 만든다</li>
 *   <li>관심 벡터마다 ANN 으로 후보를 찾고, 최신 기사를 보탠다(임베딩이 아직 없는 기사 포함)</li>
 *   <li>관심도 × 시간 감쇠로 정렬하고 탐색 슬롯을 섞는다</li>
 *   <li>노출을 파라미터 버전과 함께 feed_impression 에 남긴다</li>
 * </ol>
 *
 * <p>cursor 는 피드 id(UUID)다. 같은 피드의 다음 페이지는 이미 노출한 카드를 빼고 다시 계산한다.
 */
@Service
@RequiredArgsConstructor
public class RecommendationService {

    private final RecommendationRepository repository;
    private final RecommendationParamService paramService;

    public record FeedPage(List<Long> cardIds, String nextCursor, boolean hasNext) {
    }

    @Transactional
    public FeedPage nextPage(long userId, String cursor, int size) {
        UUID feedId = cursor == null || cursor.isBlank() ? UUID.randomUUID() : parseCursor(cursor);
        RecommendationParamService.Active active = paramService.active();
        RecommendationParams params = active.params();
        OffsetDateTime now = OffsetDateTime.now(ZoneOffset.UTC);

        InterestProfile profile = buildProfile(userId, params, now);

        OffsetDateTime windowStart = now.minusSeconds((long) (params.decay().maxAgeHours() * 3600));
        List<CandidateRow> candidates = new ArrayList<>();
        for (float[] interest : profile.interests().values()) {
            candidates.addAll(repository.findNearest(interest, params.annK(), windowStart, userId, feedId));
        }
        // 최신 기사도 후보에 넣는다. 임베딩이 아직 없는 새 기사를 놓치지 않고,
        // 후보 범위 안 기사가 모자라면 범위 밖 기사로 피드를 채우는 데도 쓴다.
        List<CandidateRow> latest = repository.findLatest(size * 3, userId, feedId);
        candidates.addAll(latest);
        List<FeedRanker.Item> ranked = FeedRanker.rank(candidates, profile, params, now);

        List<CandidateRow> explore = repository.findPopular(outOfInterestCategories(profile.weights()),
                windowStart, now.minusHours(params.explore().popularHours()), size, userId, feedId);

        int firstPosition = repository.countImpressions(feedId) + 1;
        FeedRanker.Page page = FeedRanker.compose(ranked, explore, latest, size, firstPosition,
                params.explore().every());
        repository.insertImpressions(feedId, userId, active.version(), page.items(), firstPosition);

        List<Long> ids = page.items().stream().map(FeedRanker.Item::cardId).toList();
        return new FeedPage(ids, page.hasNext() ? feedId.toString() : null, page.hasNext());
    }

    private InterestProfile buildProfile(long userId, RecommendationParams params, OffsetDateTime now) {
        List<ArticleSignals> signals = repository.findArticleSignals(
                userId, now.minusDays(params.signalLookbackDays()), params.quickSkipMs());
        Map<Long, float[]> embeddings = repository.findEmbeddings(
                signals.stream().map(ArticleSignals::cardId).toList());
        return InterestProfile.build(
                repository.findAllCategoryIds(),
                repository.findStoredWeights(userId),
                signals,
                embeddings,
                repository.findCategoryCentroids(now.minusDays(params.coldStartDays())),
                params);
    }

    /**
     * 관심 밖 카테고리: 가중치가 평균보다 낮은 카테고리.
     * 중앙값을 쓰지 않는 이유: 온보딩에서 7개 중 2개만 고르면 중앙값이 미선택 가중치와 같아져 관심 밖이 비어 버린다.
     * 모든 가중치가 같으면(온보딩 전 등) 관심 밖이 따로 없으므로 전체 카테고리에서 인기 기사를 고른다.
     */
    static List<Integer> outOfInterestCategories(Map<Integer, Double> weights) {
        double mean = weights.values().stream().mapToDouble(Double::doubleValue).average().orElse(0);
        List<Integer> below = weights.entrySet().stream()
                .filter(e -> e.getValue() < mean - 1e-9)
                .map(Map.Entry::getKey)
                .sorted()
                .toList();
        return below.isEmpty() ? weights.keySet().stream().sorted().toList() : below;
    }

    private static UUID parseCursor(String cursor) {
        try {
            return UUID.fromString(cursor);
        } catch (IllegalArgumentException e) {
            throw new ApiException(ErrorCode.INVALID_CURSOR);
        }
    }
}
