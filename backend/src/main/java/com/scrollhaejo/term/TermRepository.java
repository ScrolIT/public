package com.scrollhaejo.term;

import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface TermRepository extends JpaRepository<Term, Long> {

    /** pattern 은 이미 소문자 + '%' 로 감싼 값. 빈 검색어면 "%%" 가 들어와 전체가 매칭된다. */
    @Query("""
            select t from Term t join fetch t.category c
            where lower(t.term) like :pattern escape '\\' or lower(t.plainExplanation) like :pattern escape '\\'
            order by t.term
            """)
    List<Term> search(@Param("pattern") String pattern);

    @Query("""
            select t from Term t join fetch t.category c
            where c.code = :categoryCode
              and (lower(t.term) like :pattern escape '\\' or lower(t.plainExplanation) like :pattern escape '\\')
            order by t.term
            """)
    List<Term> searchInCategory(@Param("categoryCode") String categoryCode, @Param("pattern") String pattern);

    @Query("""
            select t from Term t join fetch t.category
            where t.id in (select nct.term.id from NewsCardTerm nct where nct.newsCard.id = :cardId)
            order by t.term
            """)
    List<Term> findByCardId(@Param("cardId") Long cardId);
}
