package com.scrollhaejo.config;

import com.scrollhaejo.auth.JwtAuthenticationFilter;
import com.scrollhaejo.auth.JwtTokenProvider;
import com.scrollhaejo.common.error.ErrorCode;
import com.scrollhaejo.common.error.ErrorResponses;
import com.scrollhaejo.newsstore.InternalApiTokenProvider;
import com.scrollhaejo.newsstore.InternalTokenFilter;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configuration.EnableWebSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter;

/**
 * 두 개의 필터 체인을 둔다.
 * <ul>
 *   <li>{@code /internal/**}: 요약 결과 저장 Lambda 같은 내부 호출자. 공유 토큰 헤더로만 인증하고 JWT 는 보지 않는다.</li>
 *   <li>그 밖: JWT 기반 stateless 인증. 비로그인 허용 경로는 api-spec 에 "비로그인" 으로 표기된 것만 연다.</li>
 * </ul>
 */
@Configuration
@EnableWebSecurity
public class SecurityConfig {

    @Bean
    @Order(1)
    public SecurityFilterChain internalApiFilterChain(HttpSecurity http, InternalApiTokenProvider internalTokenProvider)
            throws Exception {
        return http
                .securityMatcher("/internal/**")
                .csrf(csrf -> csrf.disable())
                .httpBasic(basic -> basic.disable())
                .formLogin(form -> form.disable())
                .logout(logout -> logout.disable())
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(auth -> auth.anyRequest().hasRole(InternalTokenFilter.ROLE))
                .exceptionHandling(ex -> ex.authenticationEntryPoint((request, response, e) ->
                        ErrorResponses.write(response, ErrorCode.UNAUTHORIZED)))
                .addFilterBefore(new InternalTokenFilter(internalTokenProvider), UsernamePasswordAuthenticationFilter.class)
                .build();
    }

    @Bean
    @Order(2)
    public SecurityFilterChain securityFilterChain(HttpSecurity http, JwtTokenProvider tokenProvider) throws Exception {
        return http
                .csrf(csrf -> csrf.disable())
                .httpBasic(basic -> basic.disable())
                .formLogin(form -> form.disable())
                .logout(logout -> logout.disable())
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(auth -> auth
                        .requestMatchers(HttpMethod.POST, "/api/v1/auth/signup", "/api/v1/auth/login").permitAll()
                        .requestMatchers(HttpMethod.GET, "/api/v1/categories", "/api/v1/domains").permitAll()
                        .requestMatchers("/api/health/**", "/actuator/health/**", "/actuator/info").permitAll()
                        .requestMatchers("/error").permitAll()
                        .anyRequest().authenticated())
                .exceptionHandling(ex -> ex.authenticationEntryPoint((request, response, e) ->
                        ErrorResponses.write(response, ErrorCode.UNAUTHORIZED)))
                .addFilterBefore(new JwtAuthenticationFilter(tokenProvider), UsernamePasswordAuthenticationFilter.class)
                .build();
    }

    @Bean
    public PasswordEncoder passwordEncoder() {
        return new BCryptPasswordEncoder();
    }
}
