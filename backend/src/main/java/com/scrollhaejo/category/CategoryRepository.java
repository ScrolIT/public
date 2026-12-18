package com.scrollhaejo.category;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import org.springframework.data.jpa.repository.JpaRepository;

public interface CategoryRepository extends JpaRepository<Category, Integer> {

    Optional<Category> findByCode(String code);

    List<Category> findByCodeIn(Collection<String> codes);

    List<Category> findAllByOrderByIdAsc();
}
