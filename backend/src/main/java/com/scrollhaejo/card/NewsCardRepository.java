package com.scrollhaejo.card;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface NewsCardRepository extends JpaRepository<NewsCard, Long> {

    @Query("select c from NewsCard c join fetch c.category where c.id = :id")
    Optional<NewsCard> findWithCategoryById(@Param("id") Long id);

    @Query("select c from NewsCard c join fetch c.category where c.id in :ids")
    List<NewsCard> findAllWithCategoryByIdIn(@Param("ids") Collection<Long> ids);
}
