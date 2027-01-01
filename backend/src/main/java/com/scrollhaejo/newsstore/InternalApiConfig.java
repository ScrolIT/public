package com.scrollhaejo.newsstore;

import java.time.Clock;
import lombok.extern.slf4j.Slf4j;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.util.StringUtils;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.ssm.SsmClient;

@Slf4j
@Configuration
public class InternalApiConfig {

    /**
     * 토큰 출처는 {@code internal-api.token}(고정값) → {@code internal-api.token-parameter}(SSM) 순으로 고른다.
     * 둘 다 없으면 토큰이 없는 상태로 뜨고, 내부 API 와 저장 헬스 체크는 503 을 준다.
     * SSM 자격증명은 기본 체인(dev 서버에서는 EC2 인스턴스 역할)에서 얻는다.
     */
    @Bean
    public InternalApiTokenProvider internalApiTokenProvider(InternalApiProperties props) {
        Clock clock = Clock.systemUTC();
        if (StringUtils.hasText(props.token())) {
            log.info("internal API token: fixed value from internal-api.token");
            String token = props.token();
            return new InternalApiTokenProvider(() -> token, null, clock,
                    props.tokenRefreshInterval(), props.tokenRetryInterval());
        }
        if (StringUtils.hasText(props.tokenParameter())) {
            log.info("internal API token: SSM parameter {} ({})", props.tokenParameter(), props.region());
            SsmClient ssm = SsmClient.builder().region(Region.of(props.region())).build();
            String name = props.tokenParameter();
            return new InternalApiTokenProvider(
                    () -> ssm.getParameter(r -> r.name(name).withDecryption(true)).parameter().value(),
                    ssm, clock, props.tokenRefreshInterval(), props.tokenRetryInterval());
        }
        log.warn("internal API token is not configured; /internal/** will answer 503");
        return new InternalApiTokenProvider(() -> null, null, clock,
                props.tokenRefreshInterval(), props.tokenRetryInterval());
    }
}
