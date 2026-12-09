package com.scrollhaejo.recommendation;

import java.util.Map;

/**
 * 추천 파라미터 한 세트. {@code recommendation_param_set.params}(JSONB) 를 그대로 옮긴 것이다.
 * 값은 전부 초기값이며 사용자 테스트 로그를 보고 새 버전으로 바꾼다(V6 마이그레이션의 v1 참고).
 *
 * @param signals                 신호 이름 → 점수. like, bookmark, share, complete, term_open, source_open, quick_skip, dislike
 * @param quickSkipMs             skip 이벤트의 dwell_ms 가 이보다 작으면 quick_skip 으로 본다
 * @param signalLookbackDays      신호를 읽는 기간(일). 관심 벡터와 카테고리 가중치가 모두 이 기간의 신호만 쓴다
 * @param positiveThreshold       기사별 신호 합이 이 값 이상이면 긍정 기사
 * @param maxPositivesPerCategory 카테고리마다 쓰는 최근 긍정 기사 수 상한
 * @param weight                  카테고리 가중치
 * @param decay                   시간 감쇠
 * @param coldStartDays           긍정 기사가 없는 카테고리의 관심 벡터를 만들 때 쓰는 최근 기사 기간(일)
 * @param annK                    관심 벡터 하나당 ANN 으로 가져오는 후보 수
 * @param explore                 탐색 슬롯
 * @param fallbackSimilarity      임베딩이 아직 없는 기사를 채울 때 유사도 대신 쓰는 값
 */
public record RecommendationParams(
        Map<String, Double> signals,
        int quickSkipMs,
        int signalLookbackDays,
        double positiveThreshold,
        int maxPositivesPerCategory,
        Weight weight,
        Decay decay,
        int coldStartDays,
        int annK,
        Explore explore,
        double fallbackSimilarity) {

    public double signal(String name) {
        return signals.getOrDefault(name, 0.0);
    }

    /**
     * 카테고리 가중치 = clamp(기준값 + learningRate × 그 카테고리 신호 합, min, max).
     * 기준값은 온보딩에서 저장한 값이고, 행이 없으면 unselected(온보딩을 했을 때) 또는 noOnboarding 이다.
     */
    public record Weight(double unselected, double noOnboarding, double learningRate, double min, double max) {
    }

    /**
     * 감쇠 계수 = r^(경과시간 / T).
     *
     * @param r           주기 T 가 한 번 지날 때 남는 비율 (0 < r < 1)
     * @param periodHours T (시간)
     * @param epsilon     감쇠 계수가 이 값 밑으로 내려가는 기사는 후보에서 뺀다
     */
    public record Decay(double r, double periodHours, double epsilon) {

        public double factor(double ageHours) {
            return Math.pow(r, Math.max(ageHours, 0) / periodHours);
        }

        /** 후보 범위 t_max = T × ln(ε) / ln(r) (시간). */
        public double maxAgeHours() {
            return periodHours * Math.log(epsilon) / Math.log(r);
        }
    }

    /**
     * @param every        피드 every 장마다 1장을 탐색 카드로 채운다 (5 면 5, 10, 15번째)
     * @param popularHours 인기를 셀 때 보는 최근 기간(시간)
     */
    public record Explore(int every, int popularHours) {
    }
}
