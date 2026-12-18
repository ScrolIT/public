package com.scrollhaejo.interaction;

import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.PositiveOrZero;

public record InteractionRequest(
        @NotNull Long newsCardId,
        @NotNull @Pattern(regexp = "view|dislike|skip|share|dwell|complete|term_open|source_open") String type,
        @Pattern(regexp = "unclear|not_understood|not_interested|not_helpful") String reasonCode,
        @PositiveOrZero Integer dwellMs) {
}
