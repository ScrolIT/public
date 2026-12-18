package com.scrollhaejo.card;

import com.scrollhaejo.user.UserDomain;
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

/** 도메인별 요약 + 영향 한 줄(perspective). 카드 상세의 impacts 맵은 이 테이블의 perspective 를 모은 것이다 (ERD B4). */
@Entity
@Table(name = "card_variant")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class CardVariant {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "news_card_id", nullable = false)
    private NewsCard newsCard;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "user_domain_id", nullable = false)
    private UserDomain userDomain;

    @Column(name = "summary_line1", nullable = false)
    private String summaryLine1;

    @Column(name = "summary_line2", nullable = false)
    private String summaryLine2;

    @Column(name = "summary_line3", nullable = false)
    private String summaryLine3;

    private String perspective;

    /** 사용자 도메인에 맞는 변종이 없을 때 쓰는 폴백 */
    @Column(name = "is_default", nullable = false)
    private boolean defaultVariant;

    @Column(name = "created_at", nullable = false, insertable = false, updatable = false)
    private OffsetDateTime createdAt;

    public List<String> summary() {
        return List.of(summaryLine1, summaryLine2, summaryLine3);
    }
}
