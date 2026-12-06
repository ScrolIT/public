package com.scrollhaejo.newsstore;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.within;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.time.OffsetDateTime;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.transaction.annotation.Transactional;

/**
 * POST /internal/news 와 GET /api/health/news-store. 메시지는 v3 예시(summary-pipeline/common/examples 와 같은 파일)를 쓴다.
 * 실제 DB 가 필요하다(ScrollhaejoApplicationTests 와 같다).
 * 테스트마다 롤백하므로 DB 에 행이 남지 않는다.
 */
@SpringBootTest(properties = "internal-api.token=test-token")
@AutoConfigureMockMvc
@Transactional
class NewsStoreApiTest {

    private static final String TOKEN = "test-token";
    /** 예시 메시지의 article_id. 테스트마다 다른 값으로 바꿔 끼운다. */
    private static final String EXAMPLE_ID = "c84d321ed778005051d452cc3db01ad9f14b347e00207f5c9ae1e743389401f6";

    @Autowired
    private MockMvc mvc;
    @Autowired
    private JdbcTemplate jdbc;

    /** v3 예시. */
    private String example;
    private String articleId;

    @BeforeEach
    void setUp() throws IOException {
        articleId = "%064x".formatted(System.nanoTime());
        example = read("/newsstore/news-summarized.json").replace(EXAMPLE_ID, articleId);
    }

    @Test
    void storesNewArticleThenAcceptsDuplicate() throws Exception {
        String id = send(example, TOKEN).andExpect(status().isCreated())
                .andExpect(jsonPath("$.id").isNumber())
                .andReturn().getResponse().getContentAsString().replaceAll("\\D", "");

        Map<String, Object> card = jdbc.queryForMap(
                "SELECT c.*, cat.code AS category_code FROM news_card c JOIN category cat ON cat.id = c.category_id"
                        + " WHERE c.article_id = ?", articleId);
        assertThat(card.get("id")).hasToString(id);
        assertThat(card.get("title")).isEqualTo("관리형 메시지 큐의 메시지 크기 제한이 1 MiB로 확대");
        assertThat(card.get("summary")).isEqualTo(
                "가상의 클라우드 제공업체가 관리형 메시지 큐 서비스의 메시지 크기 제한을 기존 256 KiB에서 1 MiB로 4배 늘렸습니다."
                        + " 이를 통해 사용자는 객체 스토리지에 별도로 업로드하지 않고도 웹 페이지나 로그 배치와 같은 문서를 직접 전송할 수 있게 되었습니다.");
        assertThat(card.get("summary_line1")).isEqualTo("메시지 크기 한도를 1 MiB로 확대");
        assertThat(card.get("summary_line3")).isEqualTo("기존 클라이언트 라이브러리와의 호환성 유지");
        assertThat(card.get("category_code")).isEqualTo("dev");
        assertThat(card.get("verification_status")).isEqualTo("verified");
        assertThat((Double) card.get("credibility_score")).isCloseTo((0.94 + 0.96 + 0.91) / 3.0, within(1e-9));

        Map<String, Object> verification = jdbc.queryForMap(
                "SELECT schema_version, model, prompt_version, prompt_tokens, completion_tokens,"
                        + " verifier_model, verifier_version, status, attempts, selected_attempt, match_mode,"
                        + " jsonb_array_length(lines) AS line_count,"
                        + " (lines->0->>'line')::int AS l1_no,"
                        + " (lines->0->>'passed')::boolean AS l1_passed,"
                        + " lines->0->>'quote_match' AS l1_quote_match,"
                        + " (lines->0->>'score')::double precision AS l1_score,"
                        + " lines->0->'rule'->'context_terms'->>0 AS l1_ctx_term,"
                        + " (lines->2->>'score')::double precision AS l3_score"
                        + " FROM news_card_verification WHERE news_card_id = ?",
                Long.valueOf(id));
        assertThat(((Number) verification.get("schema_version")).intValue()).isEqualTo(3);
        assertThat(verification.get("model")).isEqualTo("gemma-4-26b-a4b-it-qat-q4_0");
        assertThat(((Number) verification.get("prompt_version")).intValue()).isEqualTo(3);
        assertThat(((Number) verification.get("prompt_tokens")).intValue()).isEqualTo(724);
        assertThat(((Number) verification.get("completion_tokens")).intValue()).isEqualTo(325);
        assertThat(verification.get("verifier_model")).isEqualTo("typesafe/jev-1.14");
        assertThat(((Number) verification.get("verifier_version")).intValue()).isEqualTo(1);
        assertThat(verification.get("status")).isEqualTo("verified");
        assertThat(((Number) verification.get("attempts")).intValue()).isEqualTo(1);
        assertThat(((Number) verification.get("selected_attempt")).intValue()).isEqualTo(1);
        assertThat(verification.get("match_mode")).isEqualTo("strict");
        assertThat(((Number) verification.get("line_count")).intValue()).isEqualTo(3);
        assertThat(((Number) verification.get("l1_no")).intValue()).isEqualTo(1);
        assertThat(verification.get("l1_passed")).isEqualTo(true);
        assertThat(verification.get("l1_quote_match")).isEqualTo("strict");
        assertThat((Double) verification.get("l1_score")).isCloseTo(0.94, within(1e-9));
        assertThat(verification.get("l1_ctx_term")).isEqualTo("1 MiB");
        assertThat((Double) verification.get("l3_score")).isCloseTo(0.91, within(1e-9));

        Map<String, Object> link = jdbc.queryForMap("SELECT * FROM news_source_link WHERE news_card_id = ?",
                Long.valueOf(id));
        assertThat(link.get("link_type")).isEqualTo("original");
        assertThat(link.get("source_type")).isEqualTo("blog");
        assertThat(link.get("title")).isEqualTo("Managed message queue raises its message size limit to 1 MiB");
        assertThat(link.get("publisher")).isEqualTo("Test Stub");
        assertThat(link.get("url")).isEqualTo("https://test.scroll-it.site/stub/20261025T174054Z-cfaa8dd5");

        send(example, TOKEN).andExpect(status().isOk()).andExpect(jsonPath("$.id").value(Long.valueOf(id)));
        assertThat(count("news_card WHERE article_id = '" + articleId + "'")).isEqualTo(1);
        assertThat(count("news_source_link WHERE news_card_id = " + id)).isEqualTo(1);
        assertThat(count("news_card_verification WHERE news_card_id = " + id)).isEqualTo(1);
    }

    @Test
    void storesVersion3UnverifiedAndThreeEvidenceExcerpts() throws Exception {
        String body = example
                .replace("\"status\": \"verified\"", "\"status\": \"unverified\"")
                .replace("\"score\": 0.94", "\"score\": 0.42")
                .replace(
                        "\"The change applies to all regions at no extra cost.\"",
                        "\"The change applies to all regions at no extra cost.\", \"quote 2\", \"quote 3\"");
        String id = send(body, TOKEN).andExpect(status().isCreated())
                .andReturn().getResponse().getContentAsString().replaceAll("\\D", "");

        Map<String, Object> card = jdbc.queryForMap(
                "SELECT * FROM news_card WHERE article_id = ?", articleId);
        assertThat(card.get("verification_status")).isEqualTo("unverified");
        assertThat((Double) card.get("credibility_score")).isCloseTo((0.42 + 0.96 + 0.91) / 3.0, within(1e-9));

        Map<String, Object> verification = jdbc.queryForMap(
                "SELECT status, (lines->0->>'score')::double precision AS l1_score"
                        + " FROM news_card_verification WHERE news_card_id = ?",
                Long.valueOf(id));
        assertThat(verification.get("status")).isEqualTo("unverified");
        assertThat((Double) verification.get("l1_score")).isCloseTo(0.42, within(1e-9));
    }

    @Test
    void storesEachCategoryCode() throws Exception {
        for (String code : new String[] {"ai", "dev", "tech", "hardware", "security", "policy", "biz"}) {
            String id = "%064x".formatted(System.nanoTime());
            send(example.replace(articleId, id).replace("\"category\": \"dev\"", "\"category\": \"" + code + "\""), TOKEN)
                    .andExpect(status().isCreated());
            assertThat(jdbc.queryForObject("SELECT cat.code FROM news_card c JOIN category cat ON cat.id = c.category_id"
                    + " WHERE c.article_id = ?", String.class, id)).isEqualTo(code);
        }
    }

    @Test
    void fallsBackToCrawledAtWhenPublishedAtIsNull() throws Exception {
        String body = example.replace("\"published_at\": \"2026-10-25T17:40:54Z\"", "\"published_at\": null")
                .replace("\"crawled_at\": \"2026-10-25T17:40:54Z\"", "\"crawled_at\": \"2026-10-26T01:02:03Z\"");
        send(body, TOKEN).andExpect(status().isCreated());

        OffsetDateTime publishedAt = jdbc.queryForObject(
                "SELECT published_at FROM news_card WHERE article_id = ?", OffsetDateTime.class, articleId);
        assertThat(publishedAt.toInstant()).hasToString("2026-10-26T01:02:03Z");
    }

    @Test
    void truncatesLongTitles() throws Exception {
        String longTitle = "T".repeat(700);
        send(example.replace("Managed message queue raises its message size limit to 1 MiB", longTitle), TOKEN)
                .andExpect(status().isCreated());

        String stored = jdbc.queryForObject("SELECT l.title FROM news_source_link l"
                + " JOIN news_card c ON c.id = l.news_card_id WHERE c.article_id = ?", String.class, articleId);
        assertThat(stored).hasSize(500);
    }

    @Test
    void rejectsMalformedMessages() throws Exception {
        send("{", TOKEN).andExpect(status().isBadRequest());
        send("{}", TOKEN).andExpect(status().isBadRequest());
        send(example.replace(articleId, "not-a-hash"), TOKEN).andExpect(status().isBadRequest());
        send(example.replace("\"schema_version\": 3,\n  \"article\"", "\"schema_version\": 4,\n  \"article\""), TOKEN)
                .andExpect(status().isBadRequest());
        send(example.replace("https://test.scroll-it.site/stub/", "https://test.scroll-it.site/" + "a".repeat(2000)),
                TOKEN).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("VALIDATION_FAILED"));
        send(example.replace("\"기존 클라이언트 라이브러리와의 호환성 유지\"", "\" \""), TOKEN)
                .andExpect(status().isBadRequest());
        send(example.replace("\"category\": \"dev\"", "\"category\": \"science\""), TOKEN)
                .andExpect(status().isBadRequest());
        send(example.replace("\"evidence\": [\n          \"The change applies to all regions at no extra cost.\"\n        ]",
                "\"evidence\": []"), TOKEN).andExpect(status().isBadRequest());
        send(example.replace("\"evidence\": [\n          \"The change applies to all regions at no extra cost.\"\n        ]",
                "\"evidence\": [\"a\", \"b\", \"c\", \"d\"]"), TOKEN).andExpect(status().isBadRequest());
        send(example.replace("\"status\": \"verified\"", "\"status\": \"pending\""), TOKEN)
                .andExpect(status().isBadRequest());
        send(example.replace("\"score\": 0.94", "\"score\": 1.5"), TOKEN)
                .andExpect(status().isBadRequest());
        send(example.replace("\"score\": 0.94", "\"score\": -0.1"), TOKEN)
                .andExpect(status().isBadRequest());
        assertThat(count("news_card WHERE article_id = '" + articleId + "'")).isZero();
    }

    /** v3 전용: 구버전(v1/v2)이나 필수 블록·필드가 빠진 메시지는 거부한다. */
    @Test
    void rejectsLegacyVersionsAndMissingV3Fields() throws Exception {
        // v1, v2 거부
        send(example.replace("\"schema_version\": 3,\n  \"article\"", "\"schema_version\": 1,\n  \"article\""), TOKEN)
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("VALIDATION_FAILED"));
        send(example.replace("\"schema_version\": 3,\n  \"article\"", "\"schema_version\": 2,\n  \"article\""), TOKEN)
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("VALIDATION_FAILED"));
        // verification 누락
        send(example.substring(0, example.indexOf(",\n  \"verification\":")) + "\n}", TOKEN)
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("VALIDATION_FAILED"));
        // summarization 누락
        send(example.replace("""
                  "summarization": {
                    "model": "gemma-4-26b-a4b-it-qat-q4_0",
                    "prompt_version": 3,
                    "summarized_at": "2026-12-01T11:04:32Z",
                    "prompt_tokens": 724,
                    "completion_tokens": 325
                  },
                """, ""), TOKEN)
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("VALIDATION_FAILED"));
        // category 누락
        send(example.replace("\"category\": \"dev\",", ""), TOKEN)
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("VALIDATION_FAILED"));
        // evidence 누락
        send(example.replace(
                        ",\n        \"evidence\": [\n          \"The change applies to all regions at no extra cost.\"\n        ]",
                        ""), TOKEN)
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.error.code").value("VALIDATION_FAILED"));
        // v1 문자열 key_points
        String stringKeyPoint = example.replace(
                "      {\n"
                        + "        \"text\": \"추가 비용 없이 모든 리전에 적용\",\n"
                        + "        \"evidence\": [\n"
                        + "          \"The change applies to all regions at no extra cost.\"\n"
                        + "        ]\n"
                        + "      }",
                "      \"추가 비용 없이 모든 리전에 적용\"");
        assertThat(stringKeyPoint).isNotEqualTo(example);
        send(stringKeyPoint, TOKEN).andExpect(status().isBadRequest());
        assertThat(count("news_card WHERE article_id = '" + articleId + "'")).isZero();
    }

    @Test
    void rejectsMissingOrWrongToken() throws Exception {
        send(example, null).andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.error.code").value("UNAUTHORIZED"));
        send(example, "wrong").andExpect(status().isUnauthorized());
        // JWT 체인으로 새지 않는다: Bearer 토큰으로는 들어갈 수 없다.
        mvc.perform(post("/internal/news").header("Authorization", "Bearer x")
                        .contentType(MediaType.APPLICATION_JSON).content(example))
                .andExpect(status().isUnauthorized());
        assertThat(count("news_card WHERE article_id = '" + articleId + "'")).isZero();
    }

    @Test
    void healthIsUpWithoutAuthentication() throws Exception {
        mvc.perform(get("/api/health/news-store"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("UP"));
    }

    private String read(String resource) throws IOException {
        try (InputStream in = getClass().getResourceAsStream(resource)) {
            return new String(in.readAllBytes(), StandardCharsets.UTF_8);
        }
    }

    private ResultActions send(String body, String token) throws Exception {
        var request = post("/internal/news").contentType(MediaType.APPLICATION_JSON).content(body);
        if (token != null) {
            request.header(InternalTokenFilter.HEADER, token);
        }
        return mvc.perform(request);
    }

    private int count(String fromWhere) {
        return jdbc.queryForObject("SELECT count(*) FROM " + fromWhere, Integer.class);
    }
}
