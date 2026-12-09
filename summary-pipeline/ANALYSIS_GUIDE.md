# 요약 분석 아카이브 명세 및 Athena 조회 가이드

S3(`scrolit-dev-summary-archive-<account-id>`)에 적재되는 요약·검증 데이터의 저장 구조와 Athena 분석 쿼리 절차를 정리한다(GitHub 이슈 #63, 후속 평가 #66).

## 참조 원천 (SSOT)

열 타입과 구현 세부 사항의 기준은 아래 코드와 스키마에 있다. 이 문서는 코드만으로 드러나지 않는 규칙, 의미, 조회 방법을 다룬다.

- Glue 테이블·Athena 작업 그룹 정의: [`infra/dev/summary_archive.tf`](../infra/dev/summary_archive.tf)
- S3 적재 로직: [`summary-pipeline/storer/storer/handler.py`](storer/storer/handler.py)
- 원본 SQS v3 메시지 스키마: [`summary-pipeline/common/news-summarized-message.schema.json`](common/news-summarized-message.schema.json)
- 아키텍처 구조: [`summary-pipeline/assets/summary-archive-architecture.png`](assets/summary-archive-architecture.png)
- 설계 결정 기록: [`summary-pipeline/roadmap.md`](roadmap.md#결정-기록) (2026-12-06)

## S3 경로 구조 및 보관 정책

버킷 `scrolit-dev-summary-archive-<account-id>`는 퍼블릭 차단, `BucketOwnerEnforced`, SSE-S3(`AES256`), 버전 관리 없음으로 구성된다.

| 프리픽스 | 내용 | 보관 정책 |
| --- | --- | --- |
| `summarized/v3/dt=YYYY-MM-DD/<article_id>.json` | 저장 완료된 기사 1건 = 단일 행 NDJSON (`storer` Lambda 적재) | 영구 보관 |
| `athena-results/` | Athena 쿼리 결과(`.csv`, `.txt`, `.metadata`) | Lifecycle `expire-athena-results`로 30일 후 영구 삭제 |
| `legacy/news_card_verification-2026-12-06.jsonl` | V5 마이그레이션 전 dev DB `news_card_verification` 전체 72행 백업(`news_card_id` 3612~3683) | 영구 보관 |
| `legacy/poller-logs/poller-2026-12-06T1805Z.log` | `analysis` 적용 재기동 전 `summary-pipeline-poller-1` 로그 366줄 | 영구 보관 |

## `summarized_v3` 저장 스키마 및 규칙

Glue Data Catalog 테이블 `scrolit_dev_summary_archive.summarized_v3`는 OpenX `JsonSerDe`와 `dt` partition projection(`2026-12-01`~`NOW+1DAY`)을 사용한다.

### 열 구성 (22개 본문 열 + 1개 파티션 열)

| 구분 | 열 | 설명 |
| --- | --- | --- |
| 조인 키 | `news_card_id` (`bigint`), `article_id` (`string`) | `news_card.id`, `news_card.article_id`와 동일. 저장 API 2xx 응답의 `{"id": ...}`에서 취득 |
| 시각 (UTC) | `summarized_at`, `stored_at`, `published_at` (`string`) | ISO 8601 `Z` 문자열. `published_at`은 피드에 없으면 `NULL` |
| 기사 속성 | `category`, `site_name`, `url` (`string`), `char_count` (`int`) | 크롤링 기사 및 최종 분류 메타 |
| 요약 메타 | `schema_version`, `prompt_version`, `prompt_tokens`, `completion_tokens` (`int`), `model` (`string`) | 토큰 수는 시도 전체 누적 합계 |
| 검증 메타 | `verifier_model`, `status`, `match_mode` (`string`), `verifier_version`, `attempts`, `selected_attempt` (`int`) | 최종 채택 시도 기준 검증 상태(`verified` \| `unverified`)와 회차 |
| 시도별 줄 | `lines` (`array<struct<...>>`) | 아래 "`lines` 배열 규칙" 참고 |
| 원본 메시지 | `message` (`string`) | 원본 SQS v3 메시지 전체 JSON 문자열(`article.content.text` 포함) |
| 파티션 열 | `dt` (`string`) | JSON 본문에는 없으며 S3 경로 `dt=YYYY-MM-DD`에서 자동 주입 |

### 스키마 제약 및 불변 조건

- **`dt` 기준 시각**: `stored_at`이 아니라 `summarization.summarized_at`(UTC) 날짜로 결정된다(`summarized_at`이 없거나 파싱 불가할 때만 `stored_at` 대체).
- **시각 열이 `string`인 이유**: OpenX `JsonSerDe`는 ISO 8601 `T`/`Z` 형식 문자열을 `timestamp` 열로 역직렬화하지 못한다. 시각 비교나 간격 계산에는 `from_iso8601_timestamp(summarized_at)`을 사용한다.
- **`lines` 배열 규칙** (`attempt`, `selected`, `line`, `text`, `evidence`, `score`, `passed`, `quote_match`):
  - 2026-12-06 18:05 UTC 이전(구 `poller` 처리분, `analysis` 없음): 채택된 1개 시도의 3줄만 들어간다(`selected = true`).
  - 2026-12-06 18:05 UTC 이후(신규 `poller` 처리분, `analysis` 포함): `key_points`가 생성된 모든 시도(1~3차)의 줄이 펼쳐진다.
  - **`passed`와 `quote_match`의 `NULL` 조건**: 채택 시도(`selected = true`)에만 `verification.lines`의 값이 채워지고, 미채택 시도(`selected = false`)에서는 `NULL`이다. 원문 대조와 규칙 검사를 재현해야 하면 `message`의 원문(`$.article.content.text`)과 `evidence`로 다시 계산한다.
  - 생성·스키마 실패로 `key_points`가 없는 시도는 `lines`에 행이 생기지 않으며, 오류 문자열은 `message`의 `$.analysis.attempts`에 남는다.
- **중복·재시도 동작**:
  - 저장 API가 `201`을 주면 S3에 기록하고, `200`(기존 기사 존재)을 주면 S3 조건부 쓰기(`IfNoneMatch="*"`)를 사용한다.
  - 1차 시도에서 API `201` 성공 후 S3 쓰기만 실패해 재시도된 경우(`200`)에는 객체가 없으므로 정상 적재된다.
  - 같은 UTC 날짜에 이미 아카이브된 기사가 재요약·중복 전달된 경우(`200`)에는 S3가 `PreconditionFailed`(412)를 반환해 기존(실제 DB에 저장된) 아카이브를 보존한다.
  - 서로 다른 UTC 날짜에 동일 기사가 재요약되면 `dt` 경로가 달라 복수 행이 생길 수 있으므로, 정확히 기사당 1행이 필요한 집계에서는 `news_card_id` 기준 중복 제거(`ROW_NUMBER()`)를 적용한다.
- **`message` 열과 스키마 진화**: 원본 SQS JSON 전체를 문자열로 보관하므로 메시지에 선택 필드가 추가되어도 Glue 테이블 정의를 고치지 않고 `json_extract` / `json_extract_scalar`로 조회할 수 있다.

## Athena 실행 방법

- **리전**: `ap-northeast-2`
- **작업 그룹**: `scrolit-dev-summary-archive` (`enforce_workgroup_configuration = true`, 결과 위치 `athena-results/` 강제, 쿼리당 스캔 상한 **1 GiB**)
- **데이터베이스**: `scrolit_dev_summary_archive`
- **권장 사항**: 파티션 프루닝을 위해 조회 시 가급적 `WHERE dt >= 'YYYY-MM-DD'` 조건을 넣는다. 1 GiB 상한에 걸리면 `WHERE dt` 범위를 좁혀 재실행한다.

### AWS CLI 실행 예시

```bash
QID=$(aws athena start-query-execution \
  --region ap-northeast-2 \
  --work-group scrolit-dev-summary-archive \
  --query-execution-context Database=scrolit_dev_summary_archive \
  --query-string "SELECT dt, COUNT(*) AS total FROM summarized_v3 WHERE dt >= '2026-12-06' GROUP BY dt ORDER BY dt" \
  --query QueryExecutionId --output text)

aws athena get-query-execution \
  --region ap-northeast-2 \
  --query-execution-id "$QID" \
  --query 'QueryExecution.{State:Status.State,ScannedBytes:Statistics.DataScannedInBytes,Output:ResultConfiguration.OutputLocation}'

aws athena get-query-results \
  --region ap-northeast-2 \
  --query-execution-id "$QID" \
  --query 'ResultSet.Rows[*].Data[*].VarCharValue' --output table
```

결과 행이 많거나 CSV로 내려받을 때는 `Output` 경로의 S3 객체를 `aws s3 cp`로 받는다.

## 분석 SQL 예시

### 1. 일자별 1차 통과율, 시도 분포, `verified` 비율

```sql
SELECT
  dt,
  COUNT(*) AS total,
  ROUND(100.0 * COUNT_IF(attempts = 1 AND status = 'verified') / COUNT(*), 1) AS first_pass_pct,
  ROUND(100.0 * COUNT_IF(status = 'verified') / COUNT(*), 1) AS verified_pct,
  COUNT_IF(attempts = 1) AS att_1,
  COUNT_IF(attempts = 2) AS att_2,
  COUNT_IF(attempts = 3) AS att_3,
  COUNT_IF(match_mode = 'soft') AS soft_selected
FROM summarized_v3
WHERE dt >= '2026-12-06'
GROUP BY dt
ORDER BY dt;
```

### 2. 1차 실패 원인 분류 (`score < 0.5` vs 원문 대조 실패 추정)

`analysis` 블록이 포함된 건에서 1차 시도가 왜 재시도로 넘어갔는지 분류한다. 1차 세 줄 모두 `score >= 0.5`인데 재시도됐다면 `strict` 원문 대조 실패로 추정할 수 있다.

```sql
WITH att1 AS (
  SELECT
    news_card_id,
    dt,
    attempts,
    status,
    MIN(l.score) AS min_score,
    COUNT_IF(l.score < 0.5) AS low_score_lines
  FROM summarized_v3
  CROSS JOIN UNNEST(lines) AS t(l)
  WHERE dt >= '2026-12-06'
    AND attempts > 1
    AND l.attempt = 1
  GROUP BY news_card_id, dt, attempts, status
)
SELECT
  CASE
    WHEN low_score_lines > 0 THEN 'jev_score_below_0.5'
    ELSE 'quote_match_strict_failed'
  END AS estimated_att1_failure,
  COUNT(*) AS articles,
  COUNT_IF(status = 'verified') AS eventually_verified
FROM att1
GROUP BY 1;
```

### 3. 1차 실패 줄과 채택 줄 비교

```sql
SELECT
  news_card_id,
  category,
  attempts,
  selected_attempt,
  status,
  l.attempt,
  l.selected,
  l.line,
  l.score,
  l.quote_match,
  l.text,
  l.evidence
FROM summarized_v3
CROSS JOIN UNNEST(lines) AS t(l)
WHERE dt >= '2026-12-06'
  AND attempts > 1
ORDER BY news_card_id, l.attempt, l.line;
```

### 4. 생성·스키마·마감 오류 집계 (`message` JSON 추출)

```sql
SELECT
  dt,
  news_card_id,
  json_extract_scalar(elem, '$.attempt') AS attempt,
  json_extract_scalar(elem, '$.error') AS error
FROM summarized_v3
CROSS JOIN UNNEST(
  CAST(json_extract(message, '$.analysis.attempts') AS ARRAY(JSON))
) AS t(elem)
WHERE dt >= '2026-12-06'
  AND json_extract_scalar(elem, '$.error') IS NOT NULL
ORDER BY dt, news_card_id;
```

### 5. 카테고리·본문 길이 구간별 1차 실패율

```sql
SELECT
  category,
  COUNT(*) AS total,
  ROUND(100.0 * COUNT_IF(attempts = 1 AND status = 'verified') / COUNT(*), 1) AS first_pass_pct,
  ROUND(100.0 * COUNT_IF(status = 'unverified') / COUNT(*), 1) AS unverified_pct,
  ROUND(AVG(char_count), 0) AS avg_chars
FROM summarized_v3
WHERE dt >= '2026-12-06'
GROUP BY category
ORDER BY total DESC;
```

### 6. 오탐·검출률 라벨링용 표본 추출

Athena로 표본을 추출한 뒤 `athena-results/<query-id>.csv`를 내려받아 줄별 정답 라벨을 붙인다.

```sql
SELECT
  news_card_id,
  article_id,
  dt,
  category,
  site_name,
  status,
  attempts,
  l.attempt,
  l.selected,
  l.line,
  l.score,
  l.quote_match,
  l.text,
  array_join(l.evidence, ' || ') AS evidence_joined,
  json_extract_scalar(message, '$.article.title') AS article_title,
  json_extract_scalar(message, '$.article.content.text') AS article_text
FROM summarized_v3
CROSS JOIN UNNEST(lines) AS t(l)
WHERE dt BETWEEN '2026-12-06' AND '2026-12-13'
  AND l.selected = true
ORDER BY news_card_id, l.line;
```

## RDB(`news_card`, 행동 테이블)와 조인하기

Athena는 dev EC2의 PostgreSQL(`scrollhaejo-db`)에 직접 연결되지 않는다. 다음 두 가지 방법으로 `news_card_id` 또는 `article_id`를 잇는다.

1. **소량 ID 필터링**: dev DB에서 대상 `news_card_id` 목록을 뽑아 Athena `WHERE news_card_id IN (...)`에 넣는다.
2. **집계 조인**: dev DB에서 필요한 테이블(예: `user_like`)을 CSV/JSONL로 내보내 로컬 DuckDB 또는 별도 S3 프리픽스에서 `news_card_id`로 조인한다.

## 기존 백업(`legacy/`) 조회

V5 이전 `news_card_verification` 72행 백업(`legacy/news_card_verification-2026-12-06.jsonl`)은 별도 Glue 테이블을 두지 않았으므로, 필요 시 로컬로 내려받아 `jq`나 DuckDB로 조회한다.

```bash
aws s3 cp s3://scrolit-dev-summary-archive-<account-id>/legacy/news_card_verification-2026-12-06.jsonl /tmp/
```
