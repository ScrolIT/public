package com.scrollhaejo.newsstore;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;

/** 토큰이 placeholder 그대로면 저장 API 와 헬스 체크가 모두 503 이다. 실제 DB 가 필요하다. */
@SpringBootTest(properties = {"internal-api.token=", "internal-api.token-parameter="})
@AutoConfigureMockMvc
class NewsStoreUnavailableTest {

    @Autowired
    private MockMvc mvc;

    @Test
    void answers503WithoutToken() throws Exception {
        mvc.perform(get("/api/health/news-store"))
                .andExpect(status().isServiceUnavailable())
                .andExpect(content().json("{\"status\":\"DOWN\"}", true));
        mvc.perform(post("/internal/news").header(InternalTokenFilter.HEADER, "unset")
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isServiceUnavailable());
    }
}
