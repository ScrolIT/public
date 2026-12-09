package com.scrollhaejo.recommendation;

import com.scrollhaejo.recommendation.RecommendationRepository.CandidateRow;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.Deque;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * 점수 계산과 페이지 구성. DB 를 모르는 순수 계산이라 단위 테스트로 확인한다.
 *
 * <pre>
 * 점수   = 관심도 × r^(경과시간 / T)
 * 관심도 = 카테고리 가중치 × 유사도
 * 유사도 = 그 카테고리 최근 긍정 기사들과의 코사인 유사도 중 최댓값
 *          (긍정 기사가 없으면 관심 벡터와의 유사도, 임베딩이 없는 기사는 fallbackSimilarity)
 * </pre>
 */
public final class FeedRanker {

    private FeedRanker() {
    }

    public enum Slot {
        INTEREST("interest"), EXPLORE("explore"), FALLBACK("fallback");

        private final String code;

        Slot(String code) {
            this.code = code;
        }

        public String code() {
            return code;
        }
    }

    /** score 는 감쇠까지 적용한 최종 점수. 탐색 카드와 후보 범위 밖 카드는 null 이다. */
    public record Item(long cardId, Slot slot, Double score) {
    }

    public record Page(List<Item> items, boolean hasNext) {
    }

    /**
     * 후보 범위 안 기사를 점수 내림차순으로. 같은 기사가 여러 번 들어와도 한 번만 남긴다.
     * 임베딩이 없는 기사는 FALLBACK 슬롯으로 표시한다.
     */
    public static List<Item> rank(List<CandidateRow> candidates, InterestProfile profile,
                                  RecommendationParams params, OffsetDateTime now) {
        Map<Long, CandidateRow> unique = new LinkedHashMap<>();
        candidates.forEach(c -> unique.putIfAbsent(c.id(), c));
        double maxAge = params.decay().maxAgeHours();

        List<Item> ranked = new ArrayList<>();
        for (CandidateRow c : unique.values()) {
            double ageHours = Duration.between(c.publishedAt(), now).toSeconds() / 3600.0;
            if (ageHours > maxAge) {
                continue;
            }
            double weight = profile.weights().getOrDefault(c.categoryId(), params.weight().min());
            double similarity = similarity(c, profile, params);
            double score = weight * similarity * params.decay().factor(ageHours);
            ranked.add(new Item(c.id(), c.embedding() == null ? Slot.FALLBACK : Slot.INTEREST, score));
        }
        ranked.sort(Comparator.comparingDouble(Item::score).reversed().thenComparing(Item::cardId,
                Comparator.reverseOrder()));
        return ranked;
    }

    static double similarity(CandidateRow c, InterestProfile profile, RecommendationParams params) {
        if (c.embedding() == null) {
            return params.fallbackSimilarity();
        }
        List<float[]> positives = profile.positives().get(c.categoryId());
        double best;
        if (positives != null && !positives.isEmpty()) {
            best = positives.stream().mapToDouble(p -> Vectors.cosine(c.embedding(), p)).max().orElse(0);
        } else if (profile.interests().containsKey(c.categoryId())) {
            best = Vectors.cosine(c.embedding(), profile.interests().get(c.categoryId()));
        } else {
            best = params.fallbackSimilarity();
        }
        // 음수 유사도는 가중치와 곱하면 순위를 뒤집으므로 0 으로 자른다.
        return Math.max(best, 0);
    }

    /**
     * 한 페이지를 만든다. 피드 전체에서 every 번째 자리(5, 10, ...)는 탐색 카드를 우선 넣고,
     * 나머지 자리는 관심 순위대로 채운다. 한쪽이 바닥나면 다른 쪽으로, 둘 다 바닥나면
     * 후보 범위 밖 최신 기사(latest)로 채운다.
     *
     * @param firstPosition 이 페이지 첫 카드의 피드 내 위치(1부터). 페이지가 바뀌어도 탐색 간격을 유지하려고 받는다
     */
    public static Page compose(List<Item> ranked, List<CandidateRow> explore, List<CandidateRow> latest,
                               int size, int firstPosition, int every) {
        Set<Long> used = new HashSet<>();
        Deque<Item> interestQueue = new ArrayDeque<>(ranked);
        Deque<Item> exploreQueue = new ArrayDeque<>(explore.stream()
                .map(c -> new Item(c.id(), Slot.EXPLORE, null)).toList());
        Deque<Item> latestQueue = new ArrayDeque<>(latest.stream()
                .map(c -> new Item(c.id(), Slot.FALLBACK, null)).toList());

        List<Item> page = new ArrayList<>(size);
        for (int position = firstPosition; page.size() < size; position++) {
            boolean exploreTurn = every > 0 && position % every == 0;
            Item next = exploreTurn
                    ? firstUnused(used, exploreQueue, interestQueue, latestQueue)
                    : firstUnused(used, interestQueue, exploreQueue, latestQueue);
            if (next == null) {
                break;
            }
            used.add(next.cardId());
            page.add(next);
        }
        boolean hasNext = hasUnused(used, interestQueue) || hasUnused(used, exploreQueue)
                || hasUnused(used, latestQueue);
        return new Page(page, hasNext);
    }

    @SafeVarargs
    private static Item firstUnused(Set<Long> used, Deque<Item>... queues) {
        for (Deque<Item> queue : queues) {
            while (!queue.isEmpty()) {
                Item item = queue.pollFirst();
                if (!used.contains(item.cardId())) {
                    return item;
                }
            }
        }
        return null;
    }

    private static boolean hasUnused(Set<Long> used, Deque<Item> queue) {
        return queue.stream().anyMatch(item -> !used.contains(item.cardId()));
    }
}
