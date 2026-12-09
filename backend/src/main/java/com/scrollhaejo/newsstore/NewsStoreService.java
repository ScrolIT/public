package com.scrollhaejo.newsstore;

import com.scrollhaejo.newsstore.NewsStoreRepository.NewCard;
import com.scrollhaejo.newsstore.NewsStoreRepository.NewSourceLink;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * 요약 결과 메시지 하나를 news_card 1행 + news_source_link 1행으로 저장한다. 직군별 영향(impacts)이 있으면
 * 직군마다 card_variant 1행을 더한다. 용어(terms)가 있으면 term 에 없는 것만 넣고 카드와 news_card_term 으로 잇는다.
 * 이미 있는 용어는 처음 넣은 풀이를 그대로 둔다. 같은 용어가 기사마다 다르게 풀이되지 않게 하기 위해서다.
 * 대응표는 GitHub 이슈 #21, v2 의 카테고리는 #52, v3 의 줄글 요약과 검증 상태는 #53,
 * 분석용 상세의 S3 아카이브 이전은 #63.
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

    /** 용어 이름 끝의 괄호 풀이. NewsStoreRepository.findTermId 의 정규식과 같다. */
    private static final Pattern TERM_EXPANSION = Pattern.compile("\\s*\\([^()]*\\)\\s*$");

    private final NewsStoreRepository repository;

    public record Result(long newsCardId, boolean created) {
    }

    @Transactional
    public Result store(NewsSummarizedMessage message) {
        NewsSummarizedMessage.Article article = message.article();
        NewsSummarizedMessage.Summary summary = message.summary();
        NewsSummarizedMessage.Verification verification = message.verification();

        String category = summary.category();
        int categoryId = repository.findCategoryId(category)
                .orElseThrow(() -> new IllegalStateException("category '" + category + "' is missing"));
        OffsetDateTime publishedAt = article.publishedAt() != null ? article.publishedAt() : article.crawledAt();

        String verificationStatus = verification.status();
        List<NewsSummarizedMessage.LineVerification> lines = verification.lines();
        double credibilityScore = (lines.get(0).score() + lines.get(1).score() + lines.get(2).score()) / 3.0;

        List<String> summaryLines = summary.keyPoints().stream().map(NewsSummarizedMessage.KeyPoint::text).toList();
        NewCard card = new NewCard(categoryId, article.articleId(), truncate(summary.titleKo(), TITLE_MAX),
                summary.summary(), summaryLines, verificationStatus, credibilityScore, publishedAt);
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
        List<String> impactDomains = storeImpacts(newsCardId, message.impacts(), summaryLines);
        List<String> termNames = storeTerms(newsCardId, message.terms());
        log.info("stored article {} as news_card {} (schema v{}, category {}, verification {}, impacts {}, terms {})",
                article.articleId(), newsCardId, message.schemaVersion(), category, verificationStatus, impactDomains,
                termNames);
        return new Result(newsCardId, true);
    }

    private List<String> storeImpacts(long newsCardId, NewsSummarizedMessage.Impacts impacts, List<String> summaryLines) {
        if (impacts == null) {
            return List.of();
        }
        List<String> stored = new ArrayList<>();
        impacts.byDomainCode().forEach((code, line) -> {
            if (repository.insertVariant(newsCardId, code, summaryLines, line)) {
                stored.add(code);
            } else {
                log.warn("user_domain '{}' is missing, skipped its impact for news_card {}", code, newsCardId);
            }
        });
        return stored;
    }

    private List<String> storeTerms(long newsCardId, List<NewsSummarizedMessage.Term> terms) {
        if (terms == null) {
            return List.of();
        }
        List<String> stored = new ArrayList<>();
        for (NewsSummarizedMessage.Term term : terms) {
            String name = term.name().strip();
            var categoryId = repository.findCategoryId(term.category());
            if (categoryId.isEmpty()) {
                log.warn("category '{}' is missing, skipped the term '{}' for news_card {}", term.category(), name,
                        newsCardId);
                continue;
            }
            String baseName = TERM_EXPANSION.matcher(name.toLowerCase(Locale.ROOT)).replaceFirst("");
            long termId = repository.findTermId(baseName)
                    .or(() -> repository.insertTermIfAbsent(name, categoryId.get(), term.definition().strip(),
                            term.example() == null ? null : term.example().strip()))
                    // 동시에 다른 메시지가 같은 이름을 먼저 넣은 경우
                    .or(() -> repository.findTermId(baseName))
                    .orElseThrow(() -> new IllegalStateException("conflicting term is not visible"));
            repository.linkTerm(newsCardId, termId);
            stored.add(name);
        }
        return stored;
    }

    /** VARCHAR(n) 은 문자(코드 포인트) 수로 센다. 서로게이트 쌍을 가르지 않도록 코드 포인트 기준으로 자른다. */
    static String truncate(String value, int maxCodePoints) {
        if (value == null || value.codePointCount(0, value.length()) <= maxCodePoints) {
            return value;
        }
        return value.substring(0, value.offsetByCodePoints(0, maxCodePoints));
    }
}
