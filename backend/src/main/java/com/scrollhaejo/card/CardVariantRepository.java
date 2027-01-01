package com.scrollhaejo.card;

import java.util.Collection;
import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface CardVariantRepository extends JpaRepository<CardVariant, Long> {

    List<CardVariant> findByNewsCardIdIn(Collection<Long> cardIds);

    @Query("select v from CardVariant v join fetch v.userDomain d where v.newsCard.id = :cardId order by d.id")
    List<CardVariant> findWithDomainByCardId(@Param("cardId") Long cardId);
}
