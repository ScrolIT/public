package com.scrollhaejo.recommendation;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.within;

import com.scrollhaejo.recommendation.FeedRanker.Item;
import com.scrollhaejo.recommendation.FeedRanker.Slot;
import com.scrollhaejo.recommendation.RecommendationRepository.ArticleSignals;
import com.scrollhaejo.recommendation.RecommendationRepository.CandidateRow;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;

class FeedRankerTest {

    static final OffsetDateTime NOW = OffsetDateTime.of(2026, 12, 7, 12, 0, 0, 0, ZoneOffset.UTC);

    /** V6 마이그레이션의 v1 과 같은 값. */
    static final RecommendationParams PARAMS = new RecommendationParams(
            Map.of("like", 2.0, "bookmark", 2.0, "share", 2.0, "complete", 1.0, "term_open", 1.0,
                    "source_open", 1.0, "quick_skip", -1.0, "dislike", -2.0),
            3000, 30, 1, 50,
            new RecommendationParams.Weight(0.3, 1.0, 0.05, 0.05, 3.0),
            new RecommendationParams.Decay(0.5, 24, 0.05),
            7, 50,
            new RecommendationParams.Explore(5, 48),
            0.5);

    static final float[] LLM = {1, 0, 0};
    static final float[] VISION = {0, 1, 0};

    @Test
    void decayHalvesEveryPeriodAndCutsOffAtEpsilon() {
        RecommendationParams.Decay decay = PARAMS.decay();
        assertThat(decay.factor(0)).isEqualTo(1.0);
        assertThat(decay.factor(24)).isCloseTo(0.5, within(1e-12));
        assertThat(decay.factor(48)).isCloseTo(0.25, within(1e-12));
        // t_max = 24 × ln(0.05) / ln(0.5) ≈ 103.7 시간
        assertThat(decay.maxAgeHours()).isCloseTo(103.73, within(0.01));
        assertThat(decay.factor(decay.maxAgeHours())).isCloseTo(0.05, within(1e-12));
    }

    @Test
    void twiceTheInterestTiesWithOnePeriodOlder() {
        // r = 0.5 이면 관심도가 2배인 기사는 정확히 T 만큼 더 오래돼도 동점이다.
        InterestProfile profile = new InterestProfile(Map.of(1, 2.0, 2, 1.0), Map.of(), Map.of(1, LLM, 2, LLM));
        List<Item> ranked = FeedRanker.rank(List.of(
                new CandidateRow(10, 1, NOW.minusHours(24), LLM),
                new CandidateRow(11, 2, NOW, LLM)), profile, PARAMS, NOW);
        assertThat(ranked.get(0).score()).isCloseTo(ranked.get(1).score(), within(1e-9));
    }

    @Test
    void similarityIsMaxOverPositivesNotTheirMean() {
        // AI 카테고리에서 LLM 과 비전 기사를 둘 다 좋아했다. 평균 벡터와 비교하면 둘 다 0.71 이지만
        // 최댓값을 쓰면 각 세부 관심사와 닮은 기사가 1.0 을 받는다.
        InterestProfile profile = new InterestProfile(Map.of(1, 1.0), Map.of(1, List.of(LLM, VISION)),
                Map.of(1, new float[] {0.5f, 0.5f, 0}));
        CandidateRow llmArticle = new CandidateRow(10, 1, NOW, new float[] {0.9f, 0.1f, 0});
        assertThat(FeedRanker.similarity(llmArticle, profile, PARAMS)).isGreaterThan(0.99);
    }

    @Test
    void dropsCandidatesOlderThanMaxAgeAndMarksMissingEmbeddings() {
        InterestProfile profile = new InterestProfile(Map.of(1, 1.0), Map.of(), Map.of(1, LLM));
        List<Item> ranked = FeedRanker.rank(List.of(
                new CandidateRow(10, 1, NOW.minusHours(200), LLM),
                new CandidateRow(11, 1, NOW, null),
                new CandidateRow(11, 1, NOW, null)), profile, PARAMS, NOW);
        assertThat(ranked).extracting(Item::cardId).containsExactly(11L);
        assertThat(ranked.get(0).slot()).isEqualTo(Slot.FALLBACK);
        assertThat(ranked.get(0).score()).isCloseTo(0.5, within(1e-9));
    }

    @Test
    void everyFifthPositionIsExploreAcrossPages() {
        List<Item> ranked = List.of(1L, 2L, 3L, 4L, 5L, 6L, 7L, 8L).stream()
                .map(id -> new Item(id, Slot.INTEREST, 1.0)).toList();
        List<CandidateRow> explore = List.of(new CandidateRow(100, 5, NOW, null), new CandidateRow(101, 5, NOW, null));

        FeedRanker.Page first = FeedRanker.compose(ranked, explore, List.of(), 5, 1, 5);
        assertThat(first.items()).extracting(Item::cardId).containsExactly(1L, 2L, 3L, 4L, 100L);
        assertThat(first.hasNext()).isTrue();

        // 두 번째 페이지가 3번째 자리부터 시작하면 탐색 카드는 페이지 안 3번째(피드 5번째)에 온다.
        FeedRanker.Page second = FeedRanker.compose(ranked, explore, List.of(), 4, 3, 5);
        assertThat(second.items()).extracting(Item::slot)
                .containsExactly(Slot.INTEREST, Slot.INTEREST, Slot.EXPLORE, Slot.INTEREST);
    }

    @Test
    void fillsWithLatestWhenCandidatesRunOutAndSkipsDuplicates() {
        List<Item> ranked = List.of(new Item(1, Slot.INTEREST, 1.0));
        List<CandidateRow> latest = List.of(new CandidateRow(1, 1, NOW, null), new CandidateRow(2, 1, NOW, null));
        FeedRanker.Page page = FeedRanker.compose(ranked, List.of(), latest, 5, 1, 5);
        assertThat(page.items()).extracting(Item::cardId).containsExactly(1L, 2L);
        assertThat(page.hasNext()).isFalse();
    }

    @Test
    void profileLearnsWeightsAndUsesColdStartCentroid() {
        List<ArticleSignals> signals = List.of(
                new ArticleSignals(10, 1, Set.of("like", "complete"), NOW),   // +3, 긍정
                new ArticleSignals(11, 2, Set.of("quick_skip"), NOW));        // -1
        InterestProfile profile = InterestProfile.build(
                List.of(1, 2, 3),
                Map.of(1, 1.0),                         // 온보딩에서 1번만 골랐다
                signals,
                Map.of(10L, LLM, 11L, VISION),
                Map.of(3, VISION),
                PARAMS);

        assertThat(profile.weights().get(1)).isCloseTo(1.0 + 0.05 * 3, within(1e-9));
        assertThat(profile.weights().get(2)).isCloseTo(0.3 - 0.05, within(1e-9));
        assertThat(profile.weights().get(3)).isCloseTo(0.3, within(1e-9));
        assertThat(profile.positives().get(1)).containsExactly(LLM);
        assertThat(profile.positives()).doesNotContainKey(2);
        assertThat(profile.interests().get(3)).isEqualTo(VISION);
        assertThat(profile.interests()).doesNotContainKey(2);   // 긍정 기사도 최근 기사도 없다
    }

    @Test
    void outOfInterestIsBelowMeanOrEverythingWhenFlat() {
        assertThat(RecommendationService.outOfInterestCategories(Map.of(1, 1.0, 2, 1.0, 3, 0.3, 4, 0.3, 5, 0.3)))
                .containsExactly(3, 4, 5);
        assertThat(RecommendationService.outOfInterestCategories(Map.of(1, 1.0, 2, 1.0)))
                .containsExactly(1, 2);
    }

    @Test
    void vectorTextRoundTrip() {
        float[] v = {0.25f, -1.5f, 3f};
        assertThat(Vectors.parse(Vectors.format(v))).containsExactly(v);
    }
}
