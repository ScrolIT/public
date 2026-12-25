package com.scrollhaejo.embedding;

import java.time.Duration;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/**
 * 기사 임베딩 백필 설정.
 * API 키는 {@code apiKey}(로컬 고정값) → {@code apiKeyParameter}(SSM SecureString) 순으로 읽는다.
 *
 * @param apiKey                로컬 개발·테스트용 고정 API 키. 값이 있으면 SSM 을 읽지 않는다
 * @param apiKeyParameter       API 키를 담은 SSM SecureString 파라미터 이름 (dev 서버: {@code /scrolit/dev/openrouter-api-key})
 * @param region                SSM 리전
 * @param model                 임베딩 모델. 바꾸면 news_card_embedding 의 vector 차원과 기존 행도 함께 바꿔야 한다
 * @param baseUrl               OpenAI 호환 API 주소
 * @param batchSize             한 번에 임베딩하는 기사 수(한 요청)
 * @param interval              채우기 작업 주기
 * @param apiKeyRefreshInterval SSM 값을 다시 읽는 주기
 * @param apiKeyRetryInterval   키가 없거나 읽기에 실패했을 때 SSM 을 다시 읽는 최소 간격
 */
@ConfigurationProperties("embedding")
public record EmbeddingProperties(
        String apiKey,
        String apiKeyParameter,
        @DefaultValue("ap-northeast-2") String region,
        @DefaultValue("openai/text-embedding-3-small") String model,
        @DefaultValue("https://openrouter.ai/api/v1") String baseUrl,
        @DefaultValue("50") int batchSize,
        @DefaultValue("1m") Duration interval,
        @DefaultValue("5m") Duration apiKeyRefreshInterval,
        @DefaultValue("30s") Duration apiKeyRetryInterval) {
}
