package com.scrollhaejo.auth;

import java.time.Duration;
import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * @param secret         HS256 서명 키. 32바이트(256bit) 이상이어야 한다
 * @param accessTokenTtl access token 수명
 */
@ConfigurationProperties("jwt")
public record JwtProperties(String secret, Duration accessTokenTtl) {
}
