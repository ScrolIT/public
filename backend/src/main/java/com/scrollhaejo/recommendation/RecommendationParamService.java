package com.scrollhaejo.recommendation;

import java.time.Duration;
import java.time.Instant;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import tools.jackson.databind.json.JsonMapper;

/**
 * active 파라미터 세트를 읽는다. 값 변경을 재배포 없이 반영하려고 DB 에 두며,
 * 요청마다 DB 를 읽지 않도록 {@link #CACHE_TTL} 동안 캐시한다.
 * 새 버전으로 바꾸는 법은 docs/recommendation-design.md 의 "파라미터 바꾸기" 참고.
 */
@Service
public class RecommendationParamService {

    static final Duration CACHE_TTL = Duration.ofSeconds(60);

    public record Active(String version, RecommendationParams params) {
    }

    private final JdbcTemplate jdbc;
    private final JsonMapper jsonMapper;

    private volatile Active cached;
    private volatile Instant cachedAt = Instant.MIN;

    public RecommendationParamService(JdbcTemplate jdbc, JsonMapper jsonMapper) {
        this.jdbc = jdbc;
        this.jsonMapper = jsonMapper;
    }

    public Active active() {
        Instant now = Instant.now();
        Active current = cached;
        if (current != null && now.isBefore(cachedAt.plus(CACHE_TTL))) {
            return current;
        }
        Active loaded = jdbc.queryForObject(
                "SELECT version, params::text FROM recommendation_param_set WHERE active",
                (rs, i) -> new Active(rs.getString(1),
                        jsonMapper.readValue(rs.getString(2), RecommendationParams.class)));
        cached = loaded;
        cachedAt = now;
        return loaded;
    }
}
