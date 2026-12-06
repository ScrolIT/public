package com.scrollhaejo.common.error;

/** api-spec 0장의 에러 포맷: {@code { "error": { "code": ..., "message": ... } }} */
public record ErrorResponse(Body error) {

    public record Body(String code, String message) {
    }

    public static ErrorResponse of(String code, String message) {
        return new ErrorResponse(new Body(code, message));
    }

    public static ErrorResponse of(ErrorCode errorCode) {
        return of(errorCode.name(), errorCode.getMessage());
    }
}
