package com.scrollhaejo.user;

import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface UserCategoryPrefRepository extends JpaRepository<UserCategoryPref, Long> {

    @Query("select p from UserCategoryPref p join fetch p.category c where p.user.id = :userId order by c.id")
    List<UserCategoryPref> findWithCategoryByUserId(@Param("userId") Long userId);

    @Modifying(flushAutomatically = true)
    @Query("delete from UserCategoryPref p where p.user.id = :userId")
    void deleteAllByUserId(@Param("userId") Long userId);
}
