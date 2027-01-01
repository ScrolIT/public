package com.scrollhaejo.card;

import com.scrollhaejo.category.Category;
import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.FetchType;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.Table;
import java.time.OffsetDateTime;
import java.util.List;
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;
import org.hibernate.annotations.JdbcTypeCode;
import org.hibernate.type.SqlTypes;

/**
 * 도메인 무관 원본 메타데이터 + 폴백용 기본 요약. 도메인별 요약은 {@link CardVariant} 가 맡는다.
 * 쓰기는 요약 결과 저장 API({@code com.scrollhaejo.newsstore})만 하고, 일반 API 는 읽기만 한다.
 */
@Entity
@Table(name = "news_card")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class NewsCard {

    /** pending 카드가 이 점수 이상이면 partial 뱃지 [가정: F4 임계값] */
    static final double PARTIAL_BADGE_THRESHOLD = 0.5;

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "category_id", nullable = false)
    private Category category;

    /**
     * 원문 URL 의 SHA-256(hex 64자). 요약 결과 저장 API 가 중복 저장을 막는 키로 쓴다.
     * V3 이전에 들어간 행은 null 이다.
     */
    @Column(name = "article_id", length = 64, columnDefinition = "char(64)")
    @JdbcTypeCode(SqlTypes.CHAR)
    private String articleId;

    @Column(nullable = false, length = 500)
    private String title;

    @Column(name = "summary")
    private String summary;

    @Column(name = "summary_line1", nullable = false)
    private String summaryLine1;

    @Column(name = "summary_line2", nullable = false)
    private String summaryLine2;

    @Column(name = "summary_line3", nullable = false)
    private String summaryLine3;

    @Column(name = "thumbnail_url", length = 1000)
    private String thumbnailUrl;

    /** release / business / trend / security / opinion */
    @Column(name = "news_type", length = 20)
    private String newsType;

    @Column(name = "credibility_score")
    private Double credibilityScore;

    /** verified / unverified / pending */
    @Column(name = "verification_status", nullable = false, length = 20)
    private String verificationStatus;

    @Column(name = "published_at", nullable = false)
    private OffsetDateTime publishedAt;

    @Column(name = "expires_at")
    private OffsetDateTime expiresAt;

    @Column(name = "is_promoted", nullable = false)
    private boolean promoted;

    @Column(name = "created_at", nullable = false, insertable = false, updatable = false)
    private OffsetDateTime createdAt;

    public List<String> defaultSummary() {
        return List.of(summaryLine1, summaryLine2, summaryLine3);
    }

    /**
     * 응답용 3단계 뱃지(verified / partial / unverified). 점수 자체는 노출하지 않는다 [가정: F4].
     * pending 은 아직 검증이 끝나지 않은 상태라 점수로 partial / unverified 를 가른다.
     */
    public String verificationBadge() {
        return switch (verificationStatus) {
            case "verified" -> "verified";
            case "pending" -> credibilityScore != null && credibilityScore >= PARTIAL_BADGE_THRESHOLD
                    ? "partial"
                    : "unverified";
            default -> "unverified";
        };
    }
}
