package com.scrollhaejo.newsstore;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;

class NewsStoreServiceTest {

    @Test
    void truncateKeepsShortValues() {
        assertThat(NewsStoreService.truncate("abc", 3)).isEqualTo("abc");
        assertThat(NewsStoreService.truncate(null, 3)).isNull();
    }

    @Test
    void truncateCountsCodePoints() {
        // 이모지는 UTF-16 두 칸이지만 PostgreSQL VARCHAR 에서는 한 글자다.
        assertThat(NewsStoreService.truncate("가😀나다", 2)).isEqualTo("가😀");
        assertThat(NewsStoreService.truncate("a".repeat(600), 500)).hasSize(500);
    }
}
