package com.scrollhaejo.user.dto;

import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.PositiveOrZero;

public record CategoryPrefDto(
        @NotBlank String categoryCode,
        @NotNull @PositiveOrZero @DecimalMax("10.0") Double weight) {
}
