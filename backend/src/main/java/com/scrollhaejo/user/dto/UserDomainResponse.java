package com.scrollhaejo.user.dto;

import com.scrollhaejo.user.UserDomain;

public record UserDomainResponse(String code, String name, String summaryDepth) {

    public static UserDomainResponse from(UserDomain domain) {
        return new UserDomainResponse(domain.getCode(), domain.getName(), domain.getSummaryDepth());
    }
}
