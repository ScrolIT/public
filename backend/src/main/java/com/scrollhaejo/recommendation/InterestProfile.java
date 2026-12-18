package com.scrollhaejo.recommendation;

import com.scrollhaejo.recommendation.RecommendationRepository.ArticleSignals;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

/**
 * 한 사용자의 관심 모델. 요청마다 신호 로그에서 다시 계산하며 따로 저장하지 않는다.
 * 그래서 파라미터를 바꾸면 과거 신호에도 새 값이 그대로 적용된다.
 *
 * @param weights   카테고리 id → 가중치
 * @param positives 카테고리 id → 최근 긍정 기사 임베딩(최근 신호 순). 관심도의 최대 유사도 항에 쓴다
 * @param interests 카테고리 id → 관심 벡터. ANN 후보 검색에 쓴다
 */
public record InterestProfile(
        Map<Integer, Double> weights,
        Map<Integer, List<float[]>> positives,
        Map<Integer, float[]> interests) {

    /**
     * @param categoryIds   전체 카테고리
     * @param storedWeights 온보딩·프로필에서 저장한 가중치(user_category_pref)
     * @param signals       기간 안의 기사별 신호
     * @param embeddings    signals 에 나온 기사의 임베딩(없는 기사는 빠져 있다)
     * @param centroids     카테고리별 최근 기사 임베딩 평균(콜드 스타트용)
     */
    public static InterestProfile build(List<Integer> categoryIds, Map<Integer, Double> storedWeights,
                                        List<ArticleSignals> signals, Map<Long, float[]> embeddings,
                                        Map<Integer, float[]> centroids, RecommendationParams params) {
        RecommendationParams.Weight w = params.weight();
        double defaultBase = storedWeights.isEmpty() ? w.noOnboarding() : w.unselected();

        Map<Integer, Double> signalSum = new HashMap<>();
        Map<Integer, List<ArticleSignals>> positiveByCategory = new HashMap<>();
        for (ArticleSignals a : signals) {
            double s = score(a, params);
            signalSum.merge(a.categoryId(), s, Double::sum);
            if (s >= params.positiveThreshold() && embeddings.containsKey(a.cardId())) {
                positiveByCategory.computeIfAbsent(a.categoryId(), k -> new ArrayList<>()).add(a);
            }
        }

        Map<Integer, Double> weights = new HashMap<>();
        Map<Integer, List<float[]>> positives = new HashMap<>();
        Map<Integer, float[]> interests = new HashMap<>();
        for (int categoryId : categoryIds) {
            double base = storedWeights.getOrDefault(categoryId, defaultBase);
            double raw = base + w.learningRate() * signalSum.getOrDefault(categoryId, 0.0);
            weights.put(categoryId, Math.max(w.min(), Math.min(w.max(), raw)));

            List<ArticleSignals> recent = positiveByCategory.getOrDefault(categoryId, List.of()).stream()
                    .sorted(Comparator.comparing(ArticleSignals::lastAt).reversed())
                    .limit(params.maxPositivesPerCategory())
                    .toList();
            if (recent.isEmpty()) {
                // 콜드 스타트: 그 카테고리의 최근 기사 평균. 그것도 없으면 이 카테고리로는 ANN 을 돌리지 않는다.
                if (centroids.containsKey(categoryId)) {
                    interests.put(categoryId, centroids.get(categoryId));
                }
                continue;
            }
            List<float[]> vectors = recent.stream().map(a -> embeddings.get(a.cardId())).toList();
            positives.put(categoryId, vectors);
            interests.put(categoryId, Vectors.weightedMean(vectors,
                    recent.stream().map(a -> score(a, params)).toList()));
        }
        return new InterestProfile(weights, positives, interests);
    }

    /** 기사 하나의 신호 합. 같은 종류 신호는 한 번만 센다. */
    static double score(ArticleSignals a, RecommendationParams params) {
        return a.kinds().stream().mapToDouble(params::signal).sum();
    }
}
