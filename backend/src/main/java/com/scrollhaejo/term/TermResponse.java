package com.scrollhaejo.term;

public record TermResponse(Long id, String name, String category, String definition, String example) {

    /** category 는 join fetch 된 상태로 넘겨야 한다. */
    public static TermResponse from(Term term) {
        return new TermResponse(
                term.getId(),
                term.getTerm(),
                term.getCategory().getCode(),
                term.getPlainExplanation(),
                term.getExample());
    }
}
