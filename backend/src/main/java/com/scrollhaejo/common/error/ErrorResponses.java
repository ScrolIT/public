package com.scrollhaejo.common.error;

import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import org.springframework.http.MediaType;

/** 필터 단계라 @RestControllerAdvice 를 못 타는 곳에서 같은 에러 포맷을 직접 쓴다. */
public final class ErrorResponses {

    private ErrorResponses() {
    }

    /** ErrorCode 이름과 메시지에 따옴표가 없어 이스케이프는 생략한다. */
    public static void write(HttpServletResponse response, ErrorCode code) throws IOException {
        response.setStatus(code.getStatus().value());
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());
        response.getWriter().write(
                "{\"error\":{\"code\":\"" + code.name() + "\",\"message\":\"" + code.getMessage() + "\"}}");
    }
}
