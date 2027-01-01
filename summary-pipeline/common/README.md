# 크롤링 메시지 스키마 (v1)

크롤러가 기사 1건마다 SQS에 보내는 메시지 본문의 형식이다. 크롤러와 요약쪽이 함께 따른다.

- 스키마: [`news-crawled-message.schema.json`](news-crawled-message.schema.json) (JSON Schema 2020-12)
- 예시: [`examples/news-crawled.json`](examples/news-crawled.json), [`examples/news-crawled-truncated.json`](examples/news-crawled-truncated.json)
  - 잘린 메시지 예시는 `text`를 짧게 줄여 적었다. 실제 메시지에서는 `char_count`가 `text`의 길이와 같다.

## 큐

| 큐 | 들어가는 메시지 |
| --- | --- |
| `scrolit-dev-news-crawled` | `content.truncated`가 `false`인 메시지. 크롤러가 보낸다 |
| `scrolit-dev-news-summarized` | 요약 결과. 요약기가 보낸다. 아래 "요약 결과 메시지" 참고 |
| `scrolit-dev-news-crawled-dlq` (원문 DLQ) | 요약 처리에 3번 실패한 메시지(모델 컨텍스트를 넘는 본문 포함, SQS가 옮김), `content.truncated`가 `true`인 메시지(크롤러가 직접 보냄) |
| `scrolit-dev-news-summarized-dlq` (결과 DLQ) | 저장에 3번 실패한 요약 결과(SQS가 옮김) |

아래에서 크롤링 메시지의 "DLQ"는 원문 DLQ, 요약 결과 메시지의 "DLQ"는 결과 DLQ를 가리킨다. DLQ를 나누기 전에는 결과도 원문 DLQ로 갔으므로 [정리할 때까지](../../infra/dev/README.md#분리-전-메시지-정리) 섞여 있을 수 있다.

선정 피드 기준으로 8만 자를 넘는 기사는 거의 없다. 2026-10-24에 후보 피드 139개의 최신 기사 415건을 측정했을 때 넘은 것은 3건뿐이었고, 모두 최종 목록에서 탈락한 피드의 기사였다. 그래서 8만 자를 넘었다면 크롤러의 본문 정제 버그일 가능성이 높다고 보고, 메인 큐 대신 원문 DLQ로 보내 사람이 확인하게 한다.

DLQ마다 CloudWatch 알람이 따로 있어 메시지가 1건이라도 쌓이면 알린다([알람 전달](../../infra/dev/README.md#알람-전달-incidentio와-slack)). DLQ에서 SQS가 옮긴 메시지에는 원래 큐의 ARN이 시스템 속성 `DeadLetterQueueSourceArn`으로 붙고, 크롤러가 직접 보낸 메시지에는 없다. 큐 정의는 `infra/dev/sqs.tf`에 있다.

실패한 단계에 따라 조사할 곳이 다르다. 자세한 절차는 [infra/dev/README.md](../../infra/dev/README.md#dlq에-메시지가-왔을-때)에 있다.

| 실패한 단계 | DLQ | 먼저 볼 것 |
| --- | --- | --- |
| 수집(본문 8만 자 초과) | 원문 | `content.original_char_count`와 추출된 본문. 요약은 시도하지 않았다 |
| 요약과 검증 | 원문 | 요약기 로그의 스키마 오류, 모델 컨텍스트 초과, 검증 API 오류 |
| 저장 | 결과 | 저장 Lambda 로그, DB의 카드, S3 아카이브. DB 저장은 끝났을 수 있으며 요약을 다시 할 필요는 없다 |

원문 DLQ를 통째로 redrive해 메시지를 메인 큐에 되돌리면 잘린 메시지도 함께 옮겨진다. 요약기는 `truncated`가 `true`인 메시지도 잘린 본문 그대로 요약하므로 처리는 깨지지 않는다. 다만 잘린 본문도 아래 "모델 컨텍스트 상한"을 넘으면 다시 원문 DLQ로 간다. 크롤러 버그로 잘린 기사를 제대로 받으려면 redrive 대신 크롤러를 고친 뒤 다시 수집한다. 다만 같은 `article_id`가 이미 저장되어 있으면 처음 것만 처리하는 규칙 때문에 건너뛰므로, 잘린 기사가 요약된 적이 있다면 그 행을 먼저 지운다.

## 스키마만으로 표현되지 않는 규칙

**URL 정규화.** `url`은 피드의 링크를 아래 순서로 정규화한 값이다.

1. scheme과 host를 소문자로 바꾼다.
2. `#fragment`를 제거한다.
3. 추적 파라미터(`utm_*`, `fbclid`)를 제거한다. 나머지 쿼리 파라미터는 순서를 바꾸지 않는다.
4. 끝의 `/`는 그대로 둔다.

**`article_id`.** 정규화한 `url`의 UTF-8 바이트를 SHA-256으로 해시한 소문자 hex 64자이다.

**중복 처리.** 같은 `article_id`는 처음 저장된 것만 남긴다. 본문이 바뀌어 다시 수집되어도 처음 것만 처리한다. Standard 큐는 같은 메시지를 두 번 전달할 수 있으므로 이 검사는 필수다. 요약기는 DB를 볼 수 없으므로 요약 전에는 검사하지 않고, 결과를 저장하는 쪽이 `article_id` UNIQUE 조건으로 중복을 버린다(`INSERT ... ON CONFLICT DO NOTHING`). 그래서 중복 메시지는 요약이 한 번 더 일어날 뿐 저장은 한 번이다.

**본문.** `content.text`는 정제한 plain text이다. HTML 태그는 남기지 않는다.

**길이 상한 8만 자.** 길이는 Unicode 코드 포인트 기준이다(Python `len()`).

- 본문이 8만 자 이하이면 그대로 보낸다. `truncated`는 `false`, `original_char_count`는 `char_count`와 같다.
- 8만 자를 넘으면 앞 8만 자까지만 남기고 `truncated`를 `true`로, `original_char_count`를 자르기 전 길이로 둔다.
- 상한은 요약 모델의 컨텍스트에 맞춘 값이다. `llm/start.sh`의 `--ctx-size`가 32768 토큰이고(2026-12-01까지는 vLLM의 `--max-model-len` 32767), 영문 기준 8만 자는 약 2만 토큰이다. 남는 토큰을 프롬프트와 출력에 쓴다. 한글이 섞여도 메시지는 약 240KB 이하라 SQS 한도(1 MiB) 안에 들어간다.

**모델 컨텍스트 상한(토큰).** 8만 자 상한과는 별개의 기준이다. 요약기는 본문을 모델에 넣기 전에 모델 서버(llama-server)의 `/tokenize`로 토큰 수를 센다. 요청 하나가 쓸 수 있는 컨텍스트(`/props`의 `n_ctx`, 지금 32768)에서 출력(8192, thinking 포함)과 프롬프트·재생성 여유분(2816)을 뺀 값(21,760)을 넘으면 요약하지 않고, 바로 다시 보이게 돌려 3번 실패하게 하므로 SQS가 DLQ로 옮긴다. 앞부분만 잘라 요약하지 않는 것은 8만 자 초과 기사와 처리를 맞추기 위해서다.

- 글자당 토큰 수는 언어와 토크나이저마다 다르다. 영문 8만 자는 약 2만 토큰이라 들어가지만, 한국어는 8만 자 이하여도 넘을 수 있다.
  - `gemma-4-26B-A4B`(지금 모델): 한국어 79,000자가 37,439 토큰, 글자당 약 2.1자다(2026-12-01, 샘플 글을 반복해 잼). thinking을 켠 지금 예산(21,760)으로는 한국어 약 4만 6천 자부터 넘는다(thinking을 켜기 전 v3 예산 28,416일 때는 약 5만 9천 자, v2 예산 30,464일 때는 약 6만 4천 자, v1 예산 31,232일 때는 약 6만 6천 자).
  - `Qwen/Qwen3.5-2B`(이전 모델): 한국어 74,951자가 31,366 토큰, 글자당 약 2.4자였다(2026-10-25). 같은 글이라도 gemma가 토큰을 더 많이 써서, 모델을 바꾸며 DLQ로 가는 긴 한국어 기사가 늘었다.
- 이 상한은 모델과 모델 서버 설정에 따라 바뀐다. **모델을 바꾸거나, `--ctx-size`, 동시 처리 슬롯(`--parallel`, 요청당 컨텍스트가 `--ctx-size`를 슬롯 수로 나눈 값이 된다), 출력 토큰 수를 바꿀 때는** 8만 자 상한이 그대로여도 DLQ로 가는 기사 수가 달라진다. 그때 후보 기사의 토큰 수를 다시 재고, 8만 자 상한도 함께 검토한다.

**시각.** `published_at`과 `crawled_at`은 UTC ISO 8601이며 `Z`로 끝난다. RSS `pubDate`(RFC 822)와 Atom `updated`를 모두 이 형식으로 바꾼다. 피드에 값이 없거나 파싱에 실패하면 `published_at`은 `null`이다.

## 스키마 변경

필드를 바꾸면 `schema_version`을 올리고 `$id`의 버전도 함께 바꾼다. 요약기는 모르는 버전의 메시지를 처리하지 않는다. 바로 다시 보이게 돌려 3번 실패하게 하므로 SQS가 DLQ로 옮긴다. 요약 결과 메시지도 같은 규칙을 따른다.

예외: 저장 측(백엔드)이 무시하는 분석 전용 선택 필드(`analysis` 등)를 추가할 때는 `schema_version`을 올리지 않는다. 이 필드가 없어도 기존 검증과 저장이 그대로 동작해야 한다.

`impacts`도 버전을 올리지 않은 선택 필드다. 백엔드가 저장하지만, 없어도 카드는 그대로 저장되고 이 필드를 모르는 이전 백엔드는 무시한다(알 수 없는 필드를 무시한다). 그래서 요약기와 백엔드를 어느 쪽부터 배포해도 된다. `terms`도 같은 이유로 버전을 올리지 않았다.

## 요약 결과 메시지 (v3)

요약기가 기사 1건을 요약할 때마다 `scrolit-dev-news-summarized` 큐에 보내는 메시지다. 저장 Lambda(`storer/`)가 받아 백엔드 내부 API로 저장한다.

- 스키마: [`news-summarized-message.schema.json`](news-summarized-message.schema.json)
- 예시: [`examples/news-summarized.json`](examples/news-summarized.json)

| 필드 | 내용 |
| --- | --- |
| `article` | 요약기가 받은 크롤링 메시지 그대로. 저장 키는 `article.article_id`다 |
| `summary` | 모델 출력. 아래 표 |
| `summarization` | 모델 이름, 프롬프트 버전, 요약 시각, 시도 전체 누적 토큰 수 |
| `verification` | 요약기 내부 검증 결과(`status`: `verified` \| `unverified`, 검증 모델·버전, 시도·채택 회차, 매칭 모드, 줄별 `passed`·`quote_match`·`score`·`rule`) |
| `impacts` (선택) | 직군별 영향 한 줄(`developer`, `it_professional`, `student`, 각 200자 이하). 규칙 검사를 통과한 직군만 들어가고, 하나도 없으면 필드를 뺀다. 백엔드가 직군마다 `card_variant.perspective`에 저장한다 |
| `terms` (선택) | 요약문의 전문 용어 1~5개. 각각 `name`(요약문에 쓰인 그대로, 뒤에 괄호 풀이가 붙을 수 있음, 100자 이하), `category`(용어의 카테고리 코드), `definition`(쉬운 풀이, 300자 이하), 선택 `example`(예문, 300자 이하). 규칙 검사를 통과한 용어만 들어가고, 하나도 없으면 필드를 뺀다. 백엔드는 괄호 풀이를 뗀 이름이 같은 용어가 `term`에 있으면 그대로 쓰고(처음 풀이 유지), 없으면 넣은 뒤 `news_card_term`으로 카드와 잇는다 |
| `analysis` (선택) | 오프라인 분석용 시도별 추적(`attempts`: 실행한 각 시도의 `attempt`, `key_points`, `scores`, 생성/마감 실패 시 `error`). 백엔드는 무시하고 저장 Lambda가 S3 아카이브에 적재한다 (#63) |

| `summary` 필드 | 내용 |
| --- | --- |
| `title_ko` | 한국어 제목, 100자 이하 |
| `summary` | 한국어 요약 2~3문장, 500자 이하. `news_card.summary`에 저장한다 |
| `category` | `ai`, `dev`, `tech`, `hardware`, `security`, `policy`, `biz` 중 하나. 백엔드 `category` 테이블의 코드와 같다 |
| `key_points` | 정확히 3개. 각 항목은 `text`(한국어 요약 문장, 150자 이하)와 `evidence`(그 문장의 근거가 된 연속 원문 발췌 1~3개, 각 300자 이하) |

- `article`은 크롤링 스키마를 `$ref`로 가져온다. 검증할 때는 두 스키마를 함께 등록해야 한다(`poller/poller/message.py` 참고).
- 프롬프트를 바꾸면 `prompt_version`을 올린다. 저장된 결과가 어느 프롬프트로 만들어졌는지 구분하기 위해서다.
- **`evidence`는 번역하지 않는다.** 원문 언어 그대로 옮긴 발췌라, 영어 기사면 영어다. v3에서 요약기가 원문 대조(`strict`/`soft`)와 Jev 검증으로 각 줄을 평가하고, 최대 3회(`0.2 strict → 0.2 strict → 0.5 soft`)까지 재생성한 뒤 미통과 시 `best-of-3`를 `unverified`로 발행한다.
- **`evidence`와 분석 상세는 DB에 저장하지 않는다**(#52, #63 결정). 대조는 원문을 가진 요약기 안에서 하고, DB에는 기사 본문이 없기 때문이다. DB에는 `news_card.summary`에 줄글 요약을, `news_card.verification_status`·`credibility_score`에 최종 상태와 3줄 평균만 저장한다. 생성 메타(`model`, `prompt_version`, 토큰 수)·검증 메타·시도별 줄/근거/점수(`analysis`)·원본 메시지는 저장 Lambda가 S3 아카이브(`summarized/v3/`)에 적재해 Athena로 조회한다(기존 `news_card_verification` 테이블은 V5 마이그레이션에서 제거).
- 분류 기준은 `poller/poller/summarize.py`의 `SYSTEM_PROMPT`에 있다. 두 카테고리에 걸치는 기사는 돈 이야기(투자, 인수, 실적)면 `biz`, 법과 규제, 법원 이야기면 `policy`로 정했다.

### 버전 전환 (v2 → v3 완료)

백엔드는 v3만 받는다(2026-12-06에 결과 큐 0건, DLQ 내 요약 결과 메시지 0건을 확인한 뒤 v1/v2 지원을 제거했다).

1. 백엔드를 먼저 배포했다(Flyway V4 마이그레이션 포함).
2. 요약기를 v3로 갱신했다.
3. 결과 큐와 DLQ에 v1/v2 메시지가 남지 않은 것을 확인한 뒤 백엔드의 구버전 지원을 지웠다.

같은 `article_id`는 덮어쓰지 않으므로, 이미 `tech`로 저장된 카드는 재수집해도 다시 분류되지 않는다. 기존 카드는 재분류하지 않기로 했다(#52).

**보존 기간.** 큐의 보존 기간은 14일이고, 받는 쪽이 없는 메시지는 DLQ로 가지 않고 그대로 지워진다. 그래서 가장 오래된 메시지가 1일을 넘으면 따로 알람이 울린다.
