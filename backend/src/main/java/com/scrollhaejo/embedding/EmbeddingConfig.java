package com.scrollhaejo.embedding;

import java.time.Clock;
import lombok.extern.slf4j.Slf4j;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.util.StringUtils;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.ssm.SsmClient;

@Slf4j
@Configuration
public class EmbeddingConfig {

    /**
     * API 키 출처는 {@code embedding.api-key}(고정값) → {@code embedding.api-key-parameter}(SSM) 순으로 고른다.
     * 둘 다 없으면 비활성 상태로 뜨고 임베딩 백필 작업이 돌지 않는다.
     */
    @Bean
    public EmbeddingApiKeyProvider embeddingApiKeyProvider(EmbeddingProperties props) {
        Clock clock = Clock.systemUTC();
        if (StringUtils.hasText(props.apiKey())) {
            log.info("embedding API key: fixed value from embedding.api-key");
            String fixed = props.apiKey();
            return new EmbeddingApiKeyProvider(() -> fixed, null, clock,
                    props.apiKeyRefreshInterval(), props.apiKeyRetryInterval());
        }
        if (StringUtils.hasText(props.apiKeyParameter())) {
            log.info("embedding API key: SSM parameter {} ({})", props.apiKeyParameter(), props.region());
            SsmClient ssm = SsmClient.builder().region(Region.of(props.region())).build();
            String name = props.apiKeyParameter();
            return new EmbeddingApiKeyProvider(
                    () -> ssm.getParameter(r -> r.name(name).withDecryption(true)).parameter().value(),
                    ssm, clock, props.apiKeyRefreshInterval(), props.apiKeyRetryInterval());
        }
        log.info("embedding API key is not configured; embedding backfill is disabled");
        return new EmbeddingApiKeyProvider(() -> null, null, clock,
                props.apiKeyRefreshInterval(), props.apiKeyRetryInterval());
    }
}
