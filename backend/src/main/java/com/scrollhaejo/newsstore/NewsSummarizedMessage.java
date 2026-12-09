package com.scrollhaejo.newsstore;

import com.fasterxml.jackson.annotation.JsonProperty;
import jakarta.validation.Valid;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.time.OffsetDateTime;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 요약기가 news-summarized 큐에 보내는 v3 메시지(summary-pipeline/common/news-summarized-message.schema.json).
 * {@code key_points} 는 {@code {text, evidence}} 3개(근거 1~3개, DB 에는 저장하지 않는다)이고
 * {@code category}·{@code summarization}·{@code verification}(상태 및 줄별 상세)이 필수다.
 *
 * 선택 필드 {@code impacts} 는 직군별 영향 한 줄이며 card_variant.perspective 로 저장한다.
 * 선택 필드 {@code terms} 는 요약문의 전문 용어이며 term 과 news_card_term 으로 저장한다.
 *
 * 저장에 쓰는 필드만 읽고 나머지(본문, 저자 등)는 무시한다.
 * 길이 제한은 DB 컬럼을 넘으면 데이터가 망가지는 URL 에만 건다. 제목처럼 잘라도 되는 값은 저장할 때 자른다.
 */
public record NewsSummarizedMessage(
        @JsonProperty("schema_version") @NotNull @Min(3) @Max(3) Integer schemaVersion,
        @NotNull @Valid Article article,
        @NotNull @Valid Summary summary,
        @NotNull @Valid Summarization summarization,
        @NotNull @Valid Verification verification,
        @Valid Impacts impacts,
        @Size(max = 5) List<@NotNull @Valid Term> terms) {

    public record Article(
            @JsonProperty("article_id") @NotNull @Pattern(regexp = "^[0-9a-f]{64}$") String articleId,
            @NotBlank @Size(max = 2000) @Pattern(regexp = "^https?://[^#]+$") String url,
            @NotNull @Valid Source source,
            @NotBlank String title,
            /** 피드에 없으면 null. 그때는 crawled_at 을 대신 쓴다. */
            @JsonProperty("published_at") OffsetDateTime publishedAt,
            @JsonProperty("crawled_at") @NotNull OffsetDateTime crawledAt) {
    }

    public record Source(@JsonProperty("site_name") @NotBlank String siteName) {
    }

    /**
     * @param category category 테이블의 코드 7개 중 하나
     */
    public record Summary(
            @JsonProperty("title_ko") @NotBlank String titleKo,
            @NotBlank String summary,
            @NotNull @Pattern(regexp = "^(ai|dev|tech|hardware|security|policy|biz)$") String category,
            @JsonProperty("key_points") @NotNull @Size(min = 3, max = 3) List<@NotNull @Valid KeyPoint> keyPoints) {
    }

    /**
     * 요약 문장 하나.
     *
     * @param evidence 원문에서 그대로 옮긴 발췌(1~3개)이며 저장하지 않는다
     */
    public record KeyPoint(
            @NotBlank String text,
            @NotNull @Size(min = 1, max = 3) List<@NotBlank @Size(max = 300) String> evidence) {
    }

    public record Summarization(
            @NotBlank String model,
            @JsonProperty("prompt_version") @NotNull @Min(1) Integer promptVersion,
            @JsonProperty("prompt_tokens") @NotNull @Min(1) Integer promptTokens,
            @JsonProperty("completion_tokens") @NotNull @Min(1) Integer completionTokens) {
    }

    /** v3 요약기 검증 결과 블록. */
    public record Verification(
            @NotNull @Pattern(regexp = "^(verified|unverified)$") String status,
            @JsonProperty("verifier_model") @NotBlank String verifierModel,
            @JsonProperty("verifier_version") @NotNull @Min(1) Integer verifierVersion,
            @NotNull @Min(1) @Max(3) Integer attempts,
            @JsonProperty("selected_attempt") @NotNull @Min(1) @Max(3) Integer selectedAttempt,
            @JsonProperty("match_mode") @NotNull @Pattern(regexp = "^(strict|soft)$") String matchMode,
            @NotNull @Size(min = 3, max = 3) List<@NotNull @Valid LineVerification> lines) {
    }

    public record LineVerification(
            @NotNull Boolean passed,
            @JsonProperty("quote_match") @NotNull @Pattern(regexp = "^(strict|soft|mismatch)$") String quoteMatch,
            @NotNull @DecimalMin("0.0") @DecimalMax("1.0") Double score,
            @Valid RuleInfo rule) {
    }

    /**
     * 직군(user_domain.code)별 영향 한 줄. 요약기의 규칙 검사를 통과한 직군만 온다.
     */
    public record Impacts(
            @Size(max = 200) String developer,
            @JsonProperty("it_professional") @Size(max = 200) String itProfessional,
            @Size(max = 200) String student) {

        /** user_domain.code → 영향 한 줄. 빈 값은 뺀다. */
        public Map<String, String> byDomainCode() {
            Map<String, String> lines = new LinkedHashMap<>();
            put(lines, "developer", developer);
            put(lines, "it_professional", itProfessional);
            put(lines, "student", student);
            return lines;
        }

        private static void put(Map<String, String> lines, String code, String line) {
            if (line != null && !line.isBlank()) {
                lines.put(code, line.strip());
            }
        }
    }

    /**
     * 요약문에 나오는 전문 용어와 쉬운 풀이. 요약기의 규칙 검사를 통과한 용어만 온다.
     *
     * @param name     요약문에 쓰인 그대로의 이름. 뒤에 괄호 풀이가 붙을 수 있다("LLM (대규모 언어 모델)")
     * @param category 용어가 속한 category 코드(기사의 카테고리와 다를 수 있다)
     */
    public record Term(
            @NotBlank @Size(max = 100) String name,
            @NotNull @Pattern(regexp = "^(ai|dev|tech|hardware|security|policy|biz)$") String category,
            @NotBlank @Size(max = 300) String definition,
            @Size(max = 300) String example) {
    }

    public record RuleInfo(
            @JsonProperty("context_terms") List<String> contextTerms,
            List<String> unseen) {
    }
}
