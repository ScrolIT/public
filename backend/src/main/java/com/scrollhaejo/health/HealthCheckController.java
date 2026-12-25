package com.scrollhaejo.health;

import java.util.List;
import java.util.Map;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/health")
@RequiredArgsConstructor
public class HealthCheckController {

    private final HealthCheckRepository healthCheckRepository;

    /** DB 왕복까지 확인하는 엔드포인트. 여기가 200 이면 Postgres-Flyway-JPA 가 모두 연결된 것이다. */
    @GetMapping("/db")
    public Map<String, Object> db() {
        List<HealthCheck> rows = healthCheckRepository.findAll();
        return Map.of(
                "status", "UP",
                "rowCount", rows.size(),
                "notes", rows.stream().map(HealthCheck::getNote).toList());
    }
}
