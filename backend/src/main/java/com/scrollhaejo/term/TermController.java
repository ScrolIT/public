package com.scrollhaejo.term;

import com.scrollhaejo.common.web.CursorPageResponse;
import java.util.List;
import java.util.Locale;
import lombok.RequiredArgsConstructor;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/terms")
@RequiredArgsConstructor
public class TermController {

    private final TermRepository termRepository;

    /**
     * 용어 검색. 현재 규모(수십 건)에서는 한 번에 다 내리므로 nextCursor 는 항상 null 이다.
     * 응답 계약에 cursor 자리를 남겨둔 건 용어가 늘었을 때 페이지네이션을 붙이기 위해서다.
     */
    @GetMapping
    @Transactional(readOnly = true)
    public CursorPageResponse<TermResponse> search(
            @RequestParam(required = false) String q,
            @RequestParam(required = false) String category) {
        String keyword = q == null ? "" : q.strip().toLowerCase(Locale.ROOT);
        String pattern = "%" + escapeLike(keyword) + "%";
        List<Term> terms = category == null || category.isBlank()
                ? termRepository.search(pattern)
                : termRepository.searchInCategory(category.strip().toLowerCase(Locale.ROOT), pattern);
        return new CursorPageResponse<>(terms.stream().map(TermResponse::from).toList(), null, false);
    }

    /** 검색어 안의 %, _ 를 문자 그대로 찾도록 이스케이프한다. escape 문자 '\' 는 TermRepository 쿼리에 명시돼 있다. */
    private static String escapeLike(String keyword) {
        return keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_");
    }
}
