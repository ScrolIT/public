package com.scrollhaejo.recommendation.embedding;

import java.time.Duration;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/**
 * 기사 임베딩 설정. 추천 튜닝값이 아니라 저장된 벡터와 묶인 값이라 DB 파라미터 세트가 아니라 여기 둔다.
 *
 * @param apiKey    OpenAI API 키. 비어 있으면 채우기 작업이 돌지 않는다(피드는 임베딩 없이 최신순 대체로 동작)
 * @param model     임베딩 모델. 바꾸면 news_card_embedding 의 vector 차원과 기존 행도 함께 바꿔야 한다
 * @param baseUrl   API 주소
 * @param batchSize 한 번에 임베딩하는 기사 수(한 요청)
 * @param interval  채우기 작업 주기
 */
@ConfigurationProperties("recommendation.embedding")
public record EmbeddingProperties(
        String apiKey,
        @DefaultValue("text-embedding-3-small") String model,
        @DefaultValue("https://api.openai.com/v1") String baseUrl,
        @DefaultValue("50") int batchSize,
        @DefaultValue("1m") Duration interval) {

    public boolean enabled() {
        return apiKey != null && !apiKey.isBlank();
    }
}
