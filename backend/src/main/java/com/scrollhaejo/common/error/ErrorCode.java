package com.scrollhaejo.common.error;

import lombok.Getter;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;

@Getter
@RequiredArgsConstructor
public enum ErrorCode {

    VALIDATION_FAILED(HttpStatus.BAD_REQUEST, "요청 값이 올바르지 않습니다."),
    INVALID_CURSOR(HttpStatus.BAD_REQUEST, "cursor 값이 올바르지 않습니다."),
    INVALID_DOMAIN(HttpStatus.BAD_REQUEST, "존재하지 않는 도메인 코드입니다."),
    INVALID_CATEGORY(HttpStatus.BAD_REQUEST, "존재하지 않는 카테고리 코드입니다."),
    DUPLICATE_CATEGORY(HttpStatus.BAD_REQUEST, "같은 카테고리가 중복되었습니다."),
    INVALID_REASON_CODE(HttpStatus.BAD_REQUEST, "reasonCode 는 type=dislike 일 때만 보낼 수 있습니다."),

    UNAUTHORIZED(HttpStatus.UNAUTHORIZED, "인증이 필요합니다."),
    INVALID_CREDENTIALS(HttpStatus.UNAUTHORIZED, "이메일 또는 비밀번호가 올바르지 않습니다."),
    USER_INACTIVE(HttpStatus.FORBIDDEN, "비활성화된 계정입니다."),

    USER_NOT_FOUND(HttpStatus.NOT_FOUND, "사용자를 찾을 수 없습니다."),
    CARD_NOT_FOUND(HttpStatus.NOT_FOUND, "카드를 찾을 수 없습니다."),

    EMAIL_ALREADY_EXISTS(HttpStatus.CONFLICT, "이미 가입된 이메일입니다."),
    CONFLICT(HttpStatus.CONFLICT, "요청이 현재 데이터 상태와 충돌합니다."),

    INTERNAL_ERROR(HttpStatus.INTERNAL_SERVER_ERROR, "서버 내부 오류가 발생했습니다."),
    SERVICE_UNAVAILABLE(HttpStatus.SERVICE_UNAVAILABLE, "지금은 요청을 처리할 수 없습니다. 잠시 뒤 다시 시도하세요.");

    private final HttpStatus status;
    private final String message;
}
