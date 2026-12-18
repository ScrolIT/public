package com.scrollhaejo.user;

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
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;

/** 관심 카테고리 가중치. 행이 없는 카테고리는 기본 가중치 1.0 으로 취급한다. */
@Entity
@Table(name = "user_category_pref")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class UserCategoryPref {

    public static final double DEFAULT_WEIGHT = 1.0;

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "user_id", nullable = false)
    private User user;

    @ManyToOne(fetch = FetchType.LAZY, optional = false)
    @JoinColumn(name = "category_id", nullable = false)
    private Category category;

    @Column(nullable = false)
    private Double weight;

    public UserCategoryPref(User user, Category category, double weight) {
        this.user = user;
        this.category = category;
        this.weight = weight;
    }
}
