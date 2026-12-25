package com.scrollhaejo.user;

import java.util.List;
import java.util.Optional;
import org.springframework.data.jpa.repository.JpaRepository;

public interface UserDomainRepository extends JpaRepository<UserDomain, Integer> {

    Optional<UserDomain> findByCode(String code);

    List<UserDomain> findAllByOrderByIdAsc();
}
