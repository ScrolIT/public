package com.scrollhaejo.card;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.FetchType;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.JoinColumn;
import jakarta.persistence.ManyToOne;
import jakarta.persistence.Table;
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;

@Entity
@Table(name = "news_source_link")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class NewsSourceLink {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "news_card_id", nullable = false)
    private NewsCard newsCard;

    /** original / primary_source / reference — 1차/2차 소스 구분 */
    @Column(name = "link_type", nullable = false, length = 20)
    private String linkType;

    /** github / blog / paper / docs / news — 아이콘 표시용 */
    @Column(name = "source_type", nullable = false, length = 20)
    private String sourceType;

    @Column(nullable = false, length = 500)
    private String title;

    @Column(length = 200)
    private String publisher;

    @Column(nullable = false, length = 2000)
    private String url;

    @Column(name = "verified_fact")
    private String verifiedFact;
}
