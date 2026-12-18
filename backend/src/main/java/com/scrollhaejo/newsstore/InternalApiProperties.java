package com.scrollhaejo.newsstore;

import java.time.Duration;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;

/**
 * 내부 API({@code /internal/**}) 공유 토큰 설정. 둘 중 하나로 준다.
 *
 * @param token                로컬 개발·테스트용 고정 토큰. 값이 있으면 SSM 을 읽지 않는다
 * @param tokenParameter       토큰을 담은 SSM SecureString 파라미터 이름 (dev 서버: {@code /scrolit/dev/internal-api-token})
 * @param region               SSM 리전
 * @param tokenRefreshInterval SSM 값을 다시 읽는 주기. 토큰을 바꾸면(--rotate) 늦어도 이만큼 뒤에 반영된다
 * @param tokenRetryInterval   토큰이 틀리거나 없을 때 SSM 을 다시 읽는 최소 간격. 틀린 토큰 요청으로 SSM 호출이 몰리지 않게 한다
 */
@ConfigurationProperties("internal-api")
public record InternalApiProperties(
        String token,
        String tokenParameter,
        @DefaultValue("ap-northeast-2") String region,
        @DefaultValue("5m") Duration tokenRefreshInterval,
        @DefaultValue("30s") Duration tokenRetryInterval) {
}
