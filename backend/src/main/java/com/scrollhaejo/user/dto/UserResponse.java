package com.scrollhaejo.user.dto;

import com.scrollhaejo.user.User;
import com.scrollhaejo.user.UserCategoryPref;
import java.time.Instant;
import java.util.List;

public record UserResponse(
        Long id,
        String email,
        String nickname,
        UserDomainResponse userDomain,
        List<CategoryPrefDto> categoryPrefs,
        Instant createdAt) {

    /** user.userDomain 과 prefs.category 는 join fetch 된 상태로 넘겨야 한다. */
    public static UserResponse of(User user, List<UserCategoryPref> prefs) {
        return new UserResponse(
                user.getId(),
                user.getEmail(),
                user.getNickname(),
                UserDomainResponse.from(user.getUserDomain()),
                prefs.stream()
                        .map(p -> new CategoryPrefDto(p.getCategory().getCode(), p.getWeight()))
                        .toList(),
                user.getCreatedAt().toInstant());
    }
}
