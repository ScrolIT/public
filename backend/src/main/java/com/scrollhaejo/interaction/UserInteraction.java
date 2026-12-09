package com.scrollhaejo.interaction;

import com.scrollhaejo.card.NewsCard;
import com.scrollhaejo.user.User;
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
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;
import org.hibernate.annotations.CreationTimestamp;

/** 추가만 되는 이벤트 로그 (분석/개인화 신호). 좋아요·북마크는 여기 없다. */
@Entity
@Table(name = "user_interaction")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class UserInteraction {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "user_id", nullable = false)
    private User user;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "news_card_id", nullable = false)
    private NewsCard newsCard;

    /** view / dislike / skip / share / dwell / complete / term_open / source_open */
    @Column(nullable = false, length = 20)
    private String type;

    /** dislike 일 때만: unclear / not_understood / not_interested / not_helpful */
    @Column(name = "reason_code", length = 30)
    private String reasonCode;

    @Column(name = "dwell_ms")
    private Integer dwellMs;

    /** 기록 시점의 active 추천 파라미터 버전. 버전별 지표 비교에 쓴다. */
    @Column(name = "param_version", length = 30)
    private String paramVersion;

    @CreationTimestamp
    @Column(name = "created_at", nullable = false, updatable = false)
    private OffsetDateTime createdAt;

    public UserInteraction(User user, NewsCard newsCard, String type, String reasonCode, Integer dwellMs,
                           String paramVersion) {
        this.user = user;
        this.newsCard = newsCard;
        this.type = type;
        this.reasonCode = reasonCode;
        this.dwellMs = dwellMs;
        this.paramVersion = paramVersion;
    }
}
