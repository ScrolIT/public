package com.scrollhaejo.newsstore;

import com.scrollhaejo.common.web.IdResponse;
import jakarta.validation.Valid;
import java.util.Map;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

/**
 * 요약 결과 저장 API. 저장 Lambda(summary-pipeline/storer)가 SQS 메시지마다 한 번씩 부른다.
 * Lambda 는 2xx 만 성공으로 보고, 그 밖의 응답이면 그 메시지만 다시 시도한다.
 *
 * <table>
 *   <tr><td>201</td><td>새로 저장함</td></tr>
 *   <tr><td>200</td><td>같은 article_id 가 이미 있음</td></tr>
 *   <tr><td>400</td><td>메시지 형식이 맞지 않음 (GlobalExceptionHandler)</td></tr>
 *   <tr><td>401</td><td>토큰이 없거나 틀림 (InternalTokenFilter)</td></tr>
 *   <tr><td>503</td><td>서버에 토큰이 설정되지 않음 (InternalTokenFilter)</td></tr>
 *   <tr><td>5xx</td><td>DB 오류 등</td></tr>
 * </table>
 */
@Slf4j
@RestController
@RequiredArgsConstructor
public class NewsStoreController {

    private final NewsStoreService newsStoreService;
    private final NewsStoreRepository newsStoreRepository;
    private final InternalApiTokenProvider tokenProvider;

    @PostMapping("/internal/news")
    public ResponseEntity<IdResponse> store(@Valid @RequestBody NewsSummarizedMessage message) {
        NewsStoreService.Result result = newsStoreService.store(message);
        return ResponseEntity.status(result.created() ? HttpStatus.CREATED : HttpStatus.OK)
                .body(new IdResponse(result.newsCardId()));
    }

    /**
     * 저장 API 가 결과를 받을 준비가 됐는지. 인증 없이 열려 있다(/api/health/**).
     * 쓸 수 있는 토큰이 있고 DB 에 기본 카테고리가 있으면 200, 아니면 503 이다.
     * wake-dev.yml 은 200 일 때만 저장 Lambda 의 이벤트 소스 매핑을 켠다.
     * CloudFront 로 공개되므로 본문에는 상태 한 단어만 넣는다.
     */
    @GetMapping("/api/health/news-store")
    public ResponseEntity<Map<String, String>> health() {
        boolean ready;
        try {
            ready = tokenProvider.isReady()
                    && newsStoreRepository.findCategoryId(NewsStoreService.HEALTH_CHECK_CATEGORY).isPresent();
        } catch (RuntimeException e) {
            log.warn("news store health check failed: {}", e.toString());
            ready = false;
        }
        return ready
                ? ResponseEntity.ok(Map.of("status", "UP"))
                : ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE).body(Map.of("status", "DOWN"));
    }
}
