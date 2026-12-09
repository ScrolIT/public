package com.scrollhaejo.card;

import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;

public interface NewsSourceLinkRepository extends JpaRepository<NewsSourceLink, Long> {

    List<NewsSourceLink> findByNewsCardIdOrderByIdAsc(Long newsCardId);
}
