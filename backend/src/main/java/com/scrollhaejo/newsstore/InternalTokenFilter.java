package com.scrollhaejo.newsstore;

import com.scrollhaejo.common.error.ErrorCode;
import com.scrollhaejo.common.error.ErrorResponses;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.List;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * {@code /internal/**} 전용 필터. 공유 토큰 헤더가 맞으면 내부 호출자로 인증하고, 아니면 여기서 바로 응답한다.
 * 토큰이 틀리면 401, 서버에 토큰이 없으면 503 이다. 저장 Lambda 는 둘 다 실패로 보고 메시지를 다시 시도한다.
 * 서블릿 필터로 자동 등록되지 않도록 빈이 아니라 SecurityConfig 에서 직접 생성한다.
 */
@Slf4j
@RequiredArgsConstructor
public class InternalTokenFilter extends OncePerRequestFilter {

    /** infra/dev 의 var.internal_api_token_header, 저장 Lambda 의 TOKEN_HEADER 와 같아야 한다. */
    public static final String HEADER = "X-Internal-Token";
    public static final String ROLE = "INTERNAL";

    private final InternalApiTokenProvider tokenProvider;

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        switch (tokenProvider.check(request.getHeader(HEADER))) {
            case OK -> {
                SecurityContextHolder.getContext().setAuthentication(new UsernamePasswordAuthenticationToken(
                        "internal", null, List.of(new SimpleGrantedAuthority("ROLE_" + ROLE))));
                chain.doFilter(request, response);
            }
            case MISMATCH -> {
                log.info("rejected {} {}: missing or wrong {}", request.getMethod(), request.getRequestURI(), HEADER);
                ErrorResponses.write(response, ErrorCode.UNAUTHORIZED);
            }
            case UNAVAILABLE -> ErrorResponses.write(response, ErrorCode.SERVICE_UNAVAILABLE);
        }
    }
}
