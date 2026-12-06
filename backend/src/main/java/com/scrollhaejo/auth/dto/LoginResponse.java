package com.scrollhaejo.auth.dto;

public record LoginResponse(String accessToken, long expiresIn) {
}
