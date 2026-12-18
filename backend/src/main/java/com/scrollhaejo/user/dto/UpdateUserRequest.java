package com.scrollhaejo.user.dto;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.util.List;

/** 모든 필드 optional. null 이면 건드리지 않는다. categoryPrefs 는 넘기면 전체 교체다. */
public record UpdateUserRequest(
        @Size(min = 1, max = 50) @Pattern(regexp = ".*\\S.*", message = "공백만으로 된 닉네임은 쓸 수 없습니다.")
        String nickname,
        String userDomainCode,
        @Size(max = 50) List<@Valid CategoryPrefDto> categoryPrefs) {
}
