package com.scrollhaejo.meta;

import com.scrollhaejo.category.CategoryRepository;
import com.scrollhaejo.common.web.ItemsResponse;
import com.scrollhaejo.user.UserDomainRepository;
import com.scrollhaejo.user.dto.UserDomainResponse;
import lombok.RequiredArgsConstructor;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** 코드값 마스터. 온보딩 화면이 로그인 전에 부르므로 비로그인 허용이다. */
@RestController
@RequestMapping("/api/v1")
@RequiredArgsConstructor
@Transactional(readOnly = true)
public class MetaController {

    private final CategoryRepository categoryRepository;
    private final UserDomainRepository userDomainRepository;

    public record CategoryResponse(String code, String name) {
    }

    @GetMapping("/categories")
    public ItemsResponse<CategoryResponse> categories() {
        return new ItemsResponse<>(categoryRepository.findAllByOrderByIdAsc().stream()
                .map(c -> new CategoryResponse(c.getCode(), c.getName()))
                .toList());
    }

    @GetMapping("/domains")
    public ItemsResponse<UserDomainResponse> domains() {
        return new ItemsResponse<>(userDomainRepository.findAllByOrderByIdAsc().stream()
                .map(UserDomainResponse::from)
                .toList());
    }
}
