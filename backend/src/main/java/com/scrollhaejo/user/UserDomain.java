package com.scrollhaejo.user;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;

/** developer / it_professional / student (ERD B3 결정). 코드값은 V2 마이그레이션에서 시드한다. */
@Entity
@Table(name = "user_domain")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class UserDomain {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Integer id;

    @Column(nullable = false, unique = true, length = 30)
    private String code;

    @Column(nullable = false, length = 50)
    private String name;

    /** shallow / medium / deep */
    @Column(name = "summary_depth", nullable = false, length = 10)
    private String summaryDepth;

    private String description;
}
