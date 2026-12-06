package com.scrollhaejo.newsstore;

import com.fasterxml.jackson.annotation.JsonProperty;
import com.scrollhaejo.newsstore.NewsStoreRepository.NewCard;
import com.scrollhaejo.newsstore.NewsStoreRepository.NewSourceLink;
import com.scrollhaejo.newsstore.NewsStoreRepository.NewVerification;
import java.time.OffsetDateTime;
import java.util.List;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.ObjectMapper;

/**
 * 요약 결과 메시지 하나를 news_card 1행 + news_source_link 1행 + news_card_verification 1행으로 저장한다.
 * 대응표는 GitHub 이슈 #21, v2 의 카테고리는 #52, v3 의 줄글 요약과 검증 메타 분리는 #53.
 * 같은 article_id 가 다시 오면 아무것도 바꾸지 않고 기존 카드 id 를 돌려준다(SQS 는 같은 메시지를 두 번 줄 수 있다).
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class NewsStoreService {

    /** 헬스 체크에서 DB 카테고리 시드가 들어 있는지 확인할 때 쓰는 기준 카테고리. */
    static final String HEALTH_CHECK_CATEGORY = "tech";
    static final String LINK_TYPE = "original";
    /** RSS 피드 기사라 blog 로 둔다. 출처 유형을 분류하게 되면 메시지에서 받는다. */
    static final String SOURCE_TYPE = "blog";

    static final int TITLE_MAX = 500;
    static final int PUBLISHER_MAX = 200;
    static final int MODEL_MAX = 100;

    private final NewsStoreRepository repository;
    private final ObjectMapper objectMapper;

    public record Result(long newsCardId, boolean created) {
    }

    private record StoredLine(
            int line,
            boolean passed,
            @JsonProperty("quote_match") String quoteMatch,
            double score,
            NewsSummarizedMessage.RuleInfo rule) {
    }

    @Transactional
    public Result store(NewsSummarizedMessage message) {
        NewsSummarizedMessage.Article article = message.article();
        NewsSummarizedMessage.Summary summary = message.summary();
        NewsSummarizedMessage.Summarization summarization = message.summarization();
        NewsSummarizedMessage.Verification verification = message.verification();

        String category = summary.category();
        int categoryId = repository.findCategoryId(category)
                .orElseThrow(() -> new IllegalStateException("category '" + category + "' is missing"));
        OffsetDateTime publishedAt = article.publishedAt() != null ? article.publishedAt() : article.crawledAt();

        String verificationStatus = verification.status();
        List<NewsSummarizedMessage.LineVerification> lines = verification.lines();
        double credibilityScore = (lines.get(0).score() + lines.get(1).score() + lines.get(2).score()) / 3.0;
        List<StoredLine> storedLines = List.of(
                new StoredLine(1, lines.get(0).passed(), lines.get(0).quoteMatch(), lines.get(0).score(), lines.get(0).rule()),
                new StoredLine(2, lines.get(1).passed(), lines.get(1).quoteMatch(), lines.get(1).score(), lines.get(1).rule()),
                new StoredLine(3, lines.get(2).passed(), lines.get(2).quoteMatch(), lines.get(2).score(), lines.get(2).rule()));
        String linesJson = objectMapper.writeValueAsString(storedLines);

        NewCard card = new NewCard(categoryId, article.articleId(), truncate(summary.titleKo(), TITLE_MAX),
                summary.summary(), summary.keyPoints().stream().map(NewsSummarizedMessage.KeyPoint::text).toList(),
                verificationStatus, credibilityScore, publishedAt);
        var inserted = repository.insertCardIfAbsent(card);
        if (inserted.isEmpty()) {
            long existing = repository.findCardIdByArticleId(article.articleId())
                    .orElseThrow(() -> new IllegalStateException("conflicting article_id is not visible"));
            log.info("article {} is already stored as news_card {}", article.articleId(), existing);
            return new Result(existing, false);
        }

        long newsCardId = inserted.get();
        repository.insertSourceLink(newsCardId, new NewSourceLink(LINK_TYPE, SOURCE_TYPE,
                truncate(article.title(), TITLE_MAX), truncate(article.source().siteName(), PUBLISHER_MAX),
                article.url()));
        repository.insertVerification(newsCardId, new NewVerification(
                message.schemaVersion(),
                truncate(summarization.model(), MODEL_MAX),
                summarization.promptVersion(),
                summarization.promptTokens(),
                summarization.completionTokens(),
                truncate(verification.verifierModel(), MODEL_MAX),
                verification.verifierVersion(),
                verificationStatus,
                verification.attempts(),
                verification.selectedAttempt(),
                verification.matchMode(),
                linesJson));
        log.info("stored article {} as news_card {} (schema v{}, category {}, verification {})",
                article.articleId(), newsCardId, message.schemaVersion(), category, verificationStatus);
        return new Result(newsCardId, true);
    }

    /** VARCHAR(n) 은 문자(코드 포인트) 수로 센다. 서로게이트 쌍을 가르지 않도록 코드 포인트 기준으로 자른다. */
    static String truncate(String value, int maxCodePoints) {
        if (value == null || value.codePointCount(0, value.length()) <= maxCodePoints) {
            return value;
        }
        return value.substring(0, value.offsetByCodePoints(0, maxCodePoints));
    }
}
