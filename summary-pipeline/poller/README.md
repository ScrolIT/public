# 요약기 (poller)

`scrolit-dev-news-crawled` 큐에서 크롤링 메시지를 받아 요약 모델 서버(llama.cpp `llama-server`, [`../llm/`](../llm/RUN_GUIDE.md))로 요약하고, 결과를 `scrolit-dev-news-summarized` 큐에 보낸다. 결과를 DB에 저장하는 쪽(Lambda 예정)은 아직 없다. 메시지 형식은 [`../common/README.md`](../common/README.md)에 있다.

## 처리 흐름

```
반복:
  계속 실패해 멈춘 상태 ── 쉬는 중 → 받지 않음 (5분~60분마다 1건만 시험)
  모델 서버 /health 확인 ── 실패 → 10초 쉬고 다시 (메시지를 받지 않음)
  ReceiveMessage (1건, long polling 20초)
  JSON 파싱과 스키마 검증 ── 실패 → 바로 다시 보이게 (3번 받으면 SQS가 DLQ로)
  본문 토큰 수 확인 ── 모델 컨텍스트를 넘으면 → 바로 다시 보이게 (3번 받으면 SQS가 DLQ로)
  모델 서버 요약 호출 + 원문·Jev 검증 (최대 3회: 0.2 strict → 0.2 strict → 0.5 soft)
    ├── 모두 통과 → verification.status = "verified"
    ├── 3차까지 미통과(유효 JSON 있음) → best-of-3 선택, verification.status = "unverified"
    └── 3회 모두 생성·스키마 실패 또는 검증기 오류 → 30초, 60초 뒤 다시 보이게 (3번째 실패에 DLQ로)
  결과를 news-summarized로 전송 ── 실패 → 30초 뒤 다시 보이게
  원래 메시지 삭제
```

- **모델 서버가 죽어 있으면 메시지를 받지 않는다.** 받은 뒤 실패하면 받은 횟수가 쌓여 DLQ로 빠지기 때문이다. 메시지는 메인 큐에 남아 있다가 모델 서버가 살아나면 처리된다. 모델을 불러오는 동안에도 `/health`가 503이라 받지 않는다.
- **기사가 계속 실패하면 메시지를 받지 않는다.** 아래 "계속 실패하면 수신을 멈춘다"에서 설명한다.
- **요약 전에 중복을 확인하지 않는다.** 요약기는 DB를 볼 수 없다. 같은 기사가 두 번 오면 요약도 두 번 하고, 저장하는 쪽이 `article_id` UNIQUE 조건으로 하나를 버린다.
- **결과를 보낸 뒤에 원래 메시지를 지운다.** 삭제가 실패하면 같은 기사가 다시 요약될 뿐 결과가 사라지지는 않는다.
- **SQS 호출이 실패해도 멈추지 않는다.** boto3는 네트워크 오류나 일시적인 AWS 오류를 몇 번 다시 시도한 뒤에도 실패하면 예외를 던진다(기본 `legacy` 재시도, 연결이 안 되면 약 10초 뒤). `run()`은 SQS 예외(`BotoCoreError`, `ClientError`)를 잡아 로그를 남기고([로그](#로그)) 10초 뒤 다시 받는다. 처리 중이던 메시지는 visibility timeout이 지나면 다시 보이므로 잃어버리지 않는다. 그 밖의 예외로 프로세스가 끝나면 `compose.yml`의 `restart: unless-stopped`가 다시 띄운다.
- **SIGTERM을 받으면 처리 중인 메시지를 마치고 끝낸다.** `docker compose stop`은 2분을 기다리도록 설정했다(`compose.yml`의 `stop_grace_period`).
- 한 번에 1건씩 처리한다. 처리량이 필요해지면 모델 서버의 동시 처리 슬롯(`--parallel`)을 늘리고 요약기를 그 수만큼 띄운다. 슬롯을 늘리면 요청 하나가 쓸 수 있는 컨텍스트가 줄어든다(아래 "요약 방식").

### 계속 실패하면 수신을 멈춘다

모든 기사가 실패하는 상태에서 계속 받으면 밀린 기사가 세 번씩 실패해 전부 DLQ로 간다. 2026-12-12 장애에서 DLQ가 8건에서 1,223건으로 늘어난 이유다. 그래서 다음 중 하나면 수신을 멈춘다(`poller/breaker.py`).

- **키나 크레딧이 거부되면 첫 실패에서 멈춘다.** `JEV_AUTH_FAILED`, `LLM_AUTH_FAILED`, `JEV_BILLING_FAILED`, `LLM_BILLING_FAILED`다.
- **그 밖에는 서로 다른 메시지 6건이 연달아 실패하면 멈춘다.** 오류 코드를 가리지 않는다. 형식 오류와 길이 초과도 세므로, 크롤러와 요약기의 메시지 형식이 어긋난 경우에도 요약기를 고칠 때까지 기사가 큐에 남는다. 수신 횟수가 아니라 `message_id`로 센다. 형식이 틀린 메시지는 바로 다시 보이므로 횟수로 세면 두 건만으로 6번이 된다. 한 건이라도 성공하면 처음부터 다시 센다.

멈춘 뒤의 동작은 원인과 관계없이 같다.

- **5분 뒤 한 건만 받아 시험한다.** 성공하면 바로 정상으로 돌아간다. 어떤 이유로든 실패하면 10분, 20분, 40분, 60분으로 늘려 쉬고, 그 뒤로는 60분마다 시험한다.
- **원인을 고치고 요약기를 다시 띄우면 바로 정상으로 시작한다.** 상태를 메모리에만 두기 때문이다. 키는 환경 변수로 받으므로 이것이 보통의 복구 방법이다. 크레딧만 채웠다면 다음 시험(최대 60분)을 기다리거나 재시작한다.
- 멈출 때, 시험이 실패할 때, 그 사이 5분마다 `poller_paused`를 남기고 시험이 성공하면 `poller_resumed`를 남긴다. `poller-paused` 알람은 최근 30분을 보므로 반복해서 남겨야 `ALARM`이 유지된다. 큐가 비어 시험할 기사가 없을 때도 남긴다.
- 쉬는 동안에도 SIGTERM을 받으면 1초쯤 안에 끝난다.

감수한 점:

- **시험할 때마다 실제 기사의 수신 횟수를 1회 쓴다.** 계속 실패하면 첫 24시간에 최대 27번 받으므로 많아야 9건이 DLQ로 간다. 두 번째 조건으로 멈췄다면 그 전에 실패한 5건까지 더해 많아야 14건이다.
- **두 번째 조건은 서로 다른 메시지 5건이 이미 실패한 뒤에야 멈춘다.** 그 5건도 수신 횟수를 썼다.
- **성공할 수 없는 메시지가 큐에 많으면 뒤의 정상 기사도 기다린다.** 시험은 한 건씩만 하므로 그런 메시지를 느리게 소진한다. 급하면 사람이 메시지를 옮긴다.
- 요약 Lambda에는 이 기능이 없다. 멈춘 동안 폴백이 켜지면 Lambda가 기사를 가져간다.

### 3단계 요약 검증과 재생성 (#53)

요약기는 스키마 v3부터 기사 1건당 최대 3회까지 요약과 검증을 반복한다(`0.2 strict → 0.2 strict → 0.5 soft`).

1. **근거 원문 대조 (`verify.py`)**: 1·2차(`strict`)는 줄 시작 불릿 제거·따옴표 통일·공백 축소·소문자화 뒤 원문 제목/본문에 연속으로 포함되는지 확인한다. 3차(`soft`)는 `...` 연결과 `rules.py` 기반 미등장 수치·고유명사를 차단한 채 600자 연속 구간 내 70%·전체 75% 토큰 일치를 허용한다.
2. **규칙 검사 (`rules.py`)**: `key_points[].text`의 숫자, 단위, 버전, 식별자, 미등장 영문 표기를 추출해 `verification.lines[].rule`과 로그에 남기고, 실패 시 재생성 피드백에도 넣는다.
3. **Jev 검증 (`JevVerifier`)**: OpenRouter Decisions API(`typesafe/jev-1.14`)를 기사당 1회 호출해 3줄 각각의 근거 충족 점수(`0~1`, 통과 기준 `>= 0.5`)를 받는다. `VERIFIER_VERSION` 2(#74)부터 기사 발행일(`published_at`, 없으면 `crawled_at`)을 함께 전달하며, 미래 예측·계획·주장이 완료형 명사구로 압축된 경우뿐 아니라 이미 발생·승인·결정된 사건에 `예정`·`계획`·`전망`·`예측` 표지가 붙은 경우도 차단한다.
4. **`best-of-3` 발행**: 3차까지 모든 줄을 통과하지 못해도 유효한 JSON이 하나라도 있으면 보류하지 않고, 1~3차 중 통과 줄 수·유효 평균 점수(`quote_match == "mismatch"`인 줄은 `0.5` 감점, 저장 점수는 원본 유지)·`strict` 일치 수가 가장 높은 시도를 `verification.status = "unverified"`로 발행한다. 3회 모두 JSON 생성·스키마에 실패하거나 검증기 호출이 실패할 때만 SQS 재시도로 돌린다. 기사 1건당 전체 처리 마감은 `SUMMARY_DEADLINE_SECONDS`(기본 1,500초)로 제한해 SQS `visibility_timeout`(1,800초) 안에 전송·삭제까지 끝나도록 한다.

### 직군별 영향

요약이 확정되면(`verified`든 `unverified`든) 같은 모델 서버에 요청을 한 번 더 보내 직군(`developer`, `it_professional`, `student`)마다 "이 기사가 나에게 어떤 의미인가"를 한 줄씩 만든다. 결과 메시지의 선택 필드 `impacts`로 보내고, 백엔드는 직군마다 `card_variant.perspective`에 저장한다. 카드 상세 API의 `impacts`가 이 값이다.

- 요약 프롬프트와 검증 루프는 그대로 두려고 별도 요청으로 했다. 프롬프트는 `IMPACTS_PROMPT`이고 버전은 `IMPACTS_PROMPT_VERSION`이다.
- thinking을 끄고 출력 1,024토큰, 시간 제한 120초로 보낸다. 요약 마감(1,500초)과 더해도 SQS `visibility_timeout`(1,800초) 안에 들어간다.
- 규칙 검사(`rules.py`)로 원문에 없는 숫자, 버전, 영문 이름을 쓴 줄은 뺀다. API, AI 같은 일반 용어는 `GENERIC_TERMS`로 허용한다. 다른 직군과 똑같은 줄도 뺀다.
- 요청이 실패하거나 모든 줄이 빠지면 `impacts` 없이 발행한다. 카드는 그대로 피드에 나가고, 화면은 "아직 분석이 없어요"를 보여 준다.

### 용어 풀이

직군별 영향 다음에 요약 세 줄에서 일반 독자가 모를 만한 전문 용어를 고르고 쉬운 풀이와 예문을 만든다. 결과 메시지의 선택 필드 `terms`로 보내고, 백엔드는 `term`에 없는 용어만 넣고 카드와 `news_card_term`으로 잇는다. 앱은 요약문에서 용어 이름을 찾아 밑줄을 긋고, 누르면 풀이를 보여 준다. 용어사전 탭도 같은 `term`을 검색한다.

- 요약·영향과 분리하기 위해 3단계(후보 추출 → 필터링·축약 → 풀이 생성)로 요청한다. 프롬프트 버전은 `TERMS_PROMPT_VERSION`이다.
  1. **후보 추출 (`EXTRACT_TERMS_PROMPT`)**: 요약 세 줄에서 전문 용어 후보(최대 8개)를 최소 핵심 단위로 추출한다.
  2. **필터링·축약 (`FILTER_TERMS_PROMPT`)**: 일상어, 기초 IT 상식, 기사 특화 구문은 버리고, 수식어가 붙은 긴 후보는 핵심 용어만 남겨 최대 5개까지 추린다(예: `CGO 미사용 구현` → `CGO`). 통과 후보가 없으면 풀이 요청 없이 끝낸다.
  3. **풀이 생성 (`TERMS_PROMPT`)**: 승인된 용어만 7개 카테고리 기준과 원문을 참고해 정의·예문과 `name`·`expansion`을 분리 생성한 뒤, `name (expansion)` 형식으로 합쳐 발행한다.
- 모든 단계는 thinking을 끄고 전체 마감 시간 120초 안에서 실행한다. 요약 마감(1,500초)과 영향(120초)을 더해 1,740초로, SQS `visibility_timeout`(1,800초) 안에 들어간다.
- 규칙 검사로 이름(괄호 풀이를 뗀 부분)이 요약문에 그대로 나오지 않는 용어나 승인 목록에 없는 용어를 뺀다. 앱이 밑줄을 그을 수 없기 때문이다. AI, 앱처럼 누구나 아는 단어(`COMMON_TERMS`)와 같은 용어의 반복도 뺀다.
- 허용 문자셋 검사(`find_disallowed_chars`)로 `name`·`definition`·`example`에 한글·영문(라틴)·그리스 기호·기본 문장부호 외의 외국 스크립트(데바나가리, 키릴, 한자 등)나 제어문자가 섞인 용어는 차단하고, `expansion`에만 섞인 경우에는 병기만 생략한다.
- 풀이는 기사 밖의 일반 지식이라 원문 대조 검사를 하지 않는다. 대신 백엔드가 같은 용어를 다시 받으면 처음 풀이를 그대로 쓰므로, 새로 생긴 용어의 풀이만 확인하면 된다.
- 요청이 실패하거나 모든 용어가 빠지면 `terms` 없이 발행한다.

## 요약 방식

- 모델 서버의 OpenAI 호환 HTTP API(`/v1/chat/completions`)를 `SummaryBackend`(`poller/backend.py`)로 추상화해 `httpx`로 호출한다. 기본값(`LLM_BACKEND=llama-server`)은 로컬 llama.cpp `llama-server`([문서](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md))를 쓰고, `LLM_BACKEND=openrouter`로 바꾸면 OpenRouter(`OpenRouterBackend`)를 쓴다. `LLM_BACKEND=claude`는 Anthropic SDK로 Claude를 호출한다(아래 "Claude 백엔드"). 2026-12-01까지는 vLLM(`Qwen/Qwen3.5-2B`)을 썼다.
- 출력 형식은 `common/news-summarized-message.schema.json`의 `summary` 부분을 `response_format`(JSON schema)으로 넘겨 강제한다. 모델이 자유 형식으로 쓰고 그것을 파싱하는 것보다 안정적이다.
- 스키마 v3부터 모델은 한 번의 호출로 카테고리(`category`, 7개 코드 중 하나)와 요약 줄마다 원문 발췌(`key_points[].evidence`, 1~3개)를 함께 낸다. 근거는 번역하지 않고 원문 언어 그대로 옮기게 한다. 분류 기준과 구체적 수치·기술명·시제 표지 규칙은 `SYSTEM_PROMPT`에 있다. `PROMPT_VERSION` 5(2026-12-07, #74)부터는 유저 프롬프트에 기사 발행일(`Published: YYYY-MM-DD`, 없으면 `Crawled`)을 함께 넘기고, 기사 날짜와 본문 기준으로 이미 완료·승인·결정된 사건에는 `전망`·`예측`·`예정`·`계획`을 붙이지 않도록 지시한다.
- 요약 줄(`key_points[].text`)은 "메시지 크기 한도를 1 MiB로 확대"처럼 명사로 끝나게 지시한다. 같은 카드 안에서 "~했습니다."와 명사형이 섞이지 않게 하기 위해서다.
- 스키마의 `maxLength`와 항목 수(`minItems`, `maxItems`)도 모델 서버가 지킨다. 모델이 같은 말을 반복하기 시작해도 길이 상한에서 생성이 끝난다. 이 상한이 없을 때는 제목에 날짜를 반복하다 `max_tokens`(1024)까지 간 경우가 있었다(Qwen3.5-2B). llama-server도 지키는 것을 확인했다(2026-12-01, 제목 60자 이상과 포인트 5개를 시켜도 제한값대로 나옴).
- 추론(thinking)을 켠다(`chat_template_kwargs.enable_thinking = true`, 2026-12-05부터, `PROMPT_VERSION` 4). gemma-4의 채팅 템플릿은 이 값을 읽고 기본값은 꺼짐이다. 고정 기사로 비교했을 때 thinking을 켜면 key_points에 수치, 버전, 일정이 더 구체적으로 들어가고 카테고리 오답이 줄었다. 대신 호출 1회가 약 23초에서 약 110초로 늘었다.
  - llama-server는 thinking을 `reasoning_content`로 따로 돌려주고, JSON 스키마는 그 뒤의 답에만 적용한다. 요약기는 `content`의 JSON만 쓴다.
  - thinking 토큰 상한(`thinking_budget_tokens`, 기본 6,144)은 속도를 위한 것이 아니고, 끝나지 않는 thinking을 막기 위한 것이다. 고정 기사 6건을 상한 없이 18번 돌렸을 때 thinking은 1,701~4,225토큰(중앙값 2,648)이었다. 상한에 닿으면 llama-server가 `reasoning_budget_message`의 문장과 thinking 끝 태그를 강제로 넣고, 모델은 이어서 JSON을 쓴다. 요약기는 이 경우를 경고 로그로 남긴다.
  - 재생성 요청에는 이전 시도의 JSON만 넣고 thinking은 넣지 않는다.
  - `SUMMARY_THINKING=off`로 끌 수 있다.
- 본문은 모델 서버의 `/tokenize`로 토큰 수를 센다. 요청 하나가 쓸 수 있는 컨텍스트(`/props`의 `default_generation_settings.n_ctx`, 지금 32768)에서 출력(8192, thinking 포함)과 프롬프트·재생성 여유분(2816)을 뺀 값(21,760)을 넘으면 요약하지 않고 DLQ로 보낸다. 크롤러의 8만 자 상한과는 별개의 기준이라, 한국어는 8만 자 이하여도 넘을 수 있다. 모델이나 서버 설정을 바꾸면 이 기준도 바뀐다(`common/README.md`의 "모델 컨텍스트 상한").
  - `n_ctx`는 서버의 `--ctx-size`를 `--parallel`로 나눈 값이다. 서버가 떠 있는 동안은 바뀌지 않으므로 처음 한 번만 묻는다. 서버 설정을 바꾸면 요약기도 다시 띄운다.
  - llama-server의 `/tokenize`는 본문을 `content` 키로 받는다. vLLM처럼 `prompt`로 보내면 오류 없이 빈 목록을 돌려줘서, 토큰 수가 0이 되고 모든 기사가 길이 검사를 통과한다. `tests/test_summarize.py`가 이 경우를 잡는다.
- 프롬프트(`poller/summarize.py`의 `SYSTEM_PROMPT`, `build_user_prompt`)를 바꾸면 `PROMPT_VERSION`을 올린다.

## 로그

요약기는 로그 이벤트 하나를 UTF-8 JSON 한 줄로 쓴다(`poller/logs.py`). traceback도 `traceback` 필드 하나에 넣는다. Metric Filter가 줄 수로 실패를 세므로 한 이벤트가 여러 줄로 나뉘면 안 된다.

```json
{"timestamp": "2026-12-22T08:40:55.431Z", "level": "ERROR", "environment": "dev", "service": "poller", "event": "poller_failure", "message": "summary failed, retrying in 30 s", "stage": "verification", "error_code": "JEV_AUTH_FAILED", "http_status": 401, "error": "JevAuthError: Jev HTTP 401: API key expired", "message_id": "...", "source_queue": "scrolit-dev-news-crawled", "receive_count": 1, "article_id": "...", "duration_seconds": 71.204, "retry_in_seconds": 30, "traceback": "..."}
```

| `event` | `level` | 언제 |
| --- | --- | --- |
| `poller_failure` | `ERROR` | 받은 메시지를 처리하지 못했다. **수신 한 번에 정확히 한 줄**이다. 재수신한 메시지가 또 실패하면 다시 한 줄을 남긴다 |
| `article_processed` | `INFO` | 결과를 보내고 원래 메시지를 지웠다. `duration_seconds`, `prompt_tokens`, `completion_tokens`, `verification_status`, `attempts`가 들어 있다 |
| `sqs_error` | `ERROR` | 메시지를 받기 전의 SQS 오류(`stage=receive_message`), 재시도 대기 시간 설정 실패(`stage=change_visibility`) |
| `poller_paused` | `WARNING` | 기사가 계속 실패해 수신을 멈췄다. 멈출 때와 그 뒤 5분마다 남는다. `stage`, `error_code`, `http_status`는 마지막 실패의 값이고, `next_probe_in_seconds`는 다음 시험까지 남은 시간이다. 실패한 수신이 아니므로 `poller_failure`와 따로 센다 |
| `poller_resumed` | `INFO` | 시험한 기사가 성공해 다시 받기 시작했다. `paused_seconds`가 들어 있다 |
| `health_check_failed` | `WARNING` | 모델 서버 `/health` 확인 실패. 정상 확인은 남기지 않는다 |
| `poller_crashed` | `CRITICAL` | 예외로 프로세스가 끝났다. 시작할 때 큐 URL을 얻지 못한 경우(`stage=get_queue_url`)도 여기에 남는다 |
| `log` | 다양함 | 그 밖의 로그. 내용은 `message`에 있다 |

- `message_id`는 본문을 파싱하지 못해도 남는다. `article_id`는 읽을 수 없거나 형식이 틀리면 `null`이고, `http_status`는 HTTP 응답이 없었으면 `null`이다.
- `duration_seconds`는 메시지를 받은 때부터 잰다. `prompt_tokens`는 요약 시도를 모두 더한 값이고, 직군별 영향과 용어 풀이 요청은 포함하지 않는다.
- API 키, Bearer 토큰, 인증 헤더, AWS 키 ID는 `[REDACTED]`로 바꾼다. 환경 변수로 받은 키 값은 어디에 나오든 가린다.
- `stage`는 `parse`, `context_limit`, `generation`, `verification`, `impacts`, `terms`, `result_validation`, `send_result`, `delete_message` 중 하나다. 어느 단계인지 알 수 없는 요약 오류는 `summarize`다.

### 오류 코드

분류는 `poller/errors.py`의 `classify_failure()`가 하고 요약 Lambda도 같은 함수를 쓴다. 코드 이름은 Metric Filter가 비교하는 값이라 한쪽만 바꾸면 지표가 오류 없이 비게 된다.

| `error_code` | 뜻 |
| --- | --- |
| `JEV_AUTH_FAILED` | Jev가 HTTP 401을 반환했다. API 키가 틀렸거나 만료됐다 |
| `JEV_BILLING_FAILED` | Jev가 HTTP 402를 반환했다. OpenRouter 계정이나 키의 크레딧이 부족하다 |
| `JEV_HTTP_ERROR`, `JEV_TIMEOUT`, `JEV_CONNECTION_ERROR`, `JEV_INVALID_RESPONSE` | Jev의 다른 HTTP 오류, 시간 초과, 연결 실패, 형식이 다른 응답 |
| `LLM_AUTH_FAILED` | 요약 모델 API가 HTTP 401을 반환했다. 로컬 `llama-server`는 키를 쓰지 않으므로 OpenRouter와 Claude 백엔드에서만 나온다 |
| `LLM_BILLING_FAILED` | 요약 모델 API의 크레딧이나 결제 문제. HTTP 402, Claude의 `billing_error`, 잔액 부족 문구(`credit balance is too low`)가 있는 Claude의 HTTP 400이다. 지출 한도나 키 한도에 닿은 경우(Claude 400과 429, OpenRouter 403)는 `LLM_HTTP_ERROR`다 |
| `LLM_HTTP_ERROR`, `LLM_TIMEOUT`, `LLM_CONNECTION_ERROR` | 모델 서버의 다른 HTTP 오류, 시간 초과, 연결 실패 |
| `GENERATION_INVALID` | 생성이 중간에 끊겼거나 결과가 JSON 또는 스키마에 맞지 않는다 |
| `DEADLINE_EXCEEDED` | 기사 한 건의 마감 시간(`SUMMARY_DEADLINE_SECONDS`)을 넘었다 |
| `MESSAGE_JSON_INVALID`, `MESSAGE_SCHEMA_INVALID` | 받은 메시지가 JSON이 아니거나 스키마에 맞지 않는다 |
| `CONTEXT_LIMIT_EXCEEDED` | 본문이 모델 입력 한도를 넘었다 |
| `RESULT_INVALID` | 요약기가 만든 결과가 스키마에 맞지 않는다 |
| `AWS_API_ERROR` | AWS 호출 실패. 자세한 코드는 `aws_error_code`(예: `AccessDenied`)에 있다 |
| `MODEL_SERVER_UNHEALTHY` | `/health`가 200이 아니거나 응답하지 않았다 |
| `UNKNOWN` | 분류하지 못한 예외. `traceback`을 보고 필요하면 코드를 추가한다 |

생성은 최대 3번 시도하므로 모두 실패하면 마지막 시도의 오류로 분류한다.

### 요약 Lambda의 로그

`lambda_handler.py`도 같은 형식을 쓴다. 로그 그룹은 `/aws/lambda/scrolit-dev-summarizer`이고 다음이 로컬과 다르다.

```json
{"timestamp": "2026-12-22T18:13:44.618Z", "level": "ERROR", "environment": "dev", "service": "summarizer", "event": "summarizer_failure", "message": "lambda summarization failed", "request_id": "...", "stage": "generation", "error_code": "LLM_AUTH_FAILED", "http_status": 401, "error": "...", "message_id": "...", "source_queue": "scrolit-dev-news-crawled", "receive_count": 1, "article_id": "...", "duration_seconds": 12.345, "traceback": "..."}
```

- `service`는 `summarizer`, 실패 이벤트는 `summarizer_failure`다. **`batchItemFailures`로 돌려주는 메시지마다 정확히 한 줄**이다. 성공은 로컬과 같은 `article_processed`다.
- 생성 단계의 OpenRouter 401은 `LLM_AUTH_FAILED`, 검증 단계의 Jev 401은 `JEV_AUTH_FAILED`다.
- `request_id`로 같은 호출의 `REPORT` 줄을 찾는다.
- SSM에서 읽은 키도 읽는 즉시 마스킹 대상에 넣는다.
- Lambda 런타임의 로그 핸들러는 줄바꿈을 붙이지 않는다. `configure_lambda_logging()`이 JSON 뒤에 줄바꿈을 넣지 않으면 여러 줄이 한 이벤트로 합쳐져 Metric Filter가 읽지 못한다.
- 타임아웃이나 초기화 오류(SSM 조회 실패 등)는 이 로그를 남기지 못한다. 기존 `summarizer-errors` 알람이 잡는다.

### CloudWatch로 보내기

`compose.yml`의 Fluent Bit 사이드카가 로그를 CloudWatch Logs로 보낸다. 설정은 [`../fluent-bit/fluent-bit.yaml`](../fluent-bit/fluent-bit.yaml)에 있다. AWS 밖에서 도는 구간의 수집기를 특정 클라우드에 묶지 않으려고 CloudWatch Agent 대신 골랐다. 보낼 곳을 바꿀 때는 `outputs`만 고친다. 저장과 알람은 CloudWatch를 쓴다.

| 로그 그룹 | 볼륨과 파일 | 내용 |
| --- | --- | --- |
| `/scrolit/dev/poller` | `poller-logs`의 `poller-<UTC 시각>.log` | 이 문서의 JSON 로그 |
| `/scrolit/dev/llm` | `llm-logs`의 `llama-server-<UTC 시각>.log` | `llama-server` 로그([RUN_GUIDE](../llm/RUN_GUIDE.md#로그-수집)) |

- **로그 그룹은 Terraform이 만든다**(`infra/dev/logs.tf`, 보존 기간 30일). Fluent Bit에는 그룹을 만들 권한이 없으므로 `infra/dev`를 먼저 apply한다.
- **자격 증명은 요약기와 같은 `~/.aws` 프로필을 쓴다.** 프로필 이름은 `scrolit-poller`이고 IAM 사용자는 `scrolit-dev-poller`다. `POLLER_AWS_PROFILE`로 바꾸면 요약기와 Fluent Bit에 함께 적용된다.
- **로그 줄을 바꾸지 않고 보낸다.** 파서는 줄 앞의 UTC 시각을 이벤트 시각으로 읽고 줄 전체를 `log`에 담는다. 출력의 `log_key: log`가 그 값만 보낸다. 이 설정을 빼면 `{"log": "{...}"}`로 감싸져 Metric Filter가 오류 없이 0건이 된다.
- **보내지 못한 줄은 디스크에 둔다.** Fluent Bit는 전송에 성공했을 때가 아니라 줄을 읽었을 때 위치를 저장한다. `storage.type: filesystem`이 없으면 전송 전에 재시작할 때 줄을 잃는다. 재시도는 횟수 제한 없이 최대 60초 간격으로 한다.
- **컨테이너를 다시 만들어도 이어진다.** 로그 파일은 `poller-logs`와 `llm-logs`에, 읽은 위치와 보내지 못한 줄은 `fluent-bit-state`에 있다. `docker compose down -v`는 볼륨까지 지우므로 쓰지 않는다.
- **파일 이름은 바꾸지 않는다.** 10 MiB가 차면 새 시각을 붙인 파일을 열고 5개까지만 남긴다. Fluent Bit는 위치를 inode와 경로로 구분하므로 이름을 바꾸면 새 파일로 보고 다시 보낼 수 있다.
- **Fluent Bit가 멈춰도 요약은 계속된다.** 다시 뜨면 밀린 줄을 보낸다. 다만 멈춘 사이 파일이 5개를 넘어 지워진 줄은 보내지 못한다. CloudWatch에만 연결되지 않은 때는 읽은 줄이 디스크에 있어 파일이 지워져도 남는다.
- 새 파일은 5초마다 찾고, 읽은 줄은 5초마다 보낸다.

2026-12-23에 Fluent Bit 5.2.2를 가짜 CloudWatch 엔드포인트에 연결해 확인했다. 아래 모든 경우에 유실과 중복이 없었고, 보낸 줄은 원문과 같았다.

- 기록 중 회전, 컨테이너를 지운 사이의 기록과 회전, 읽는 중 강제 종료(`SIGKILL`) 2번
- 503 장애 중 원본 파일 삭제, 정지, 강제 종료
- 로그 그룹 없음(`ResourceNotFoundException`)과 권한 없음(`AccessDeniedException`) 뒤의 복구
- 지워진 파일의 inode를 새 파일이 다시 쓴 경우. 파일이 5초도 남지 않고 지워지도록 회전시키면 찾기 전에 사라진 줄을 잃는다. 기본 설정에서는 열흘쯤 남는다.

**2026-12-26(KST)에 실제 CloudWatch로도 확인했다.** poller 로그 파일의 11,900줄과 `/scrolit/dev/poller`의 이벤트가 유실과 중복 없이 같았다. 모델 서버는 꺼져 있어 `/scrolit/dev/llm`은 확인하지 못했다.

적용한 뒤 확인한다. `terraform apply`와 `docker compose up`은 운영자가 직접 실행한다.

```bash
cd summary-pipeline
docker compose up -d --build
docker compose ps fluent-bit                          # Up이어야 한다
docker compose logs fluent-bit | grep -E 'error|warn' # AccessDenied, not found가 없어야 한다
AWS_PROFILE=<관리자 프로필> aws logs tail /scrolit/dev/poller --since 10m --region ap-northeast-2
AWS_PROFILE=<관리자 프로필> aws logs tail /scrolit/dev/llm --since 10m --region ap-northeast-2
```

- `fluent-bit.yaml`이나 프로필을 바꾸면 컨테이너를 다시 만든다: `docker compose up -d --force-recreate fluent-bit`
- 재생성 확인: `docker compose up -d --force-recreate poller fluent-bit` 뒤에도 이전 로그가 조회되고 같은 줄이 두 번 나오지 않는지 본다.

### Metric Filter 패턴 (#87)

Metric Filter와 알람은 [`infra/dev/runtime_errors.tf`](../../infra/dev/runtime_errors.tf)에 있다. 패턴의 조건은 `tests/test_failure_logs.py`와 `tests/test_lambda_logs.py`가 확인한다. `poller_paused` 패턴도 `aws logs test-metric-filter`에서 해당 로그만 찾았다(2026-12-26). 알람별 대응은 [알람 대응표](../../report/2026-12-19-postmortem/current-alarm-list.md#3-요약)를 본다.

```
# /scrolit/dev/poller
{ $.event = "poller_paused" }
{ $.event = "poller_failure" && $.error_code = "UNKNOWN" }
# /aws/lambda/scrolit-dev-summarizer
{ $.event = "summarizer_failure" && $.error_code = "LLM_AUTH_FAILED" }
{ $.event = "summarizer_failure" && $.error_code = "JEV_AUTH_FAILED" }
```

로컬 요약기의 알람은 두 개다. `poller_paused`는 수신을 멈췄을 때 긴급으로 알리고, 원인은 그 줄의 `error_code`로 구분한다. `UNKNOWN`은 로컬만 세며, 한 건부터 확인 필요로 알린다(#92). 요약 Lambda의 `UNKNOWN`과 다른 오류 코드는 Logs Insights로 조회한다.

### Logs Insights 조회

`/scrolit/dev/poller`에서 실행한다. 요약 Lambda는 로그 그룹을 바꾸고 `poller_failure`를 `summarizer_failure`로 바꾼다. 처리 시간과 입력 토큰 분포:

```
filter event = "article_processed"
| stats count(*) as articles, pct(duration_seconds, 50) as p50, pct(duration_seconds, 90) as p90, pct(duration_seconds, 99) as p99, max(duration_seconds) as longest, max(prompt_tokens) as max_prompt_tokens by bin(1d)
```

단계와 원인별 실패 수:

```
filter event = "poller_failure"
| stats count(*) as failures, max(duration_seconds) as longest by stage, error_code, http_status
| sort failures desc
```

**원문 큐의 30분 가시성 제한은 그대로 둔다.** 이전 형식의 컨테이너 로그로 2026-12-19부터 22일까지 성공한 1,032건을 재면 중앙값 179초, p90 501초, p99 663초, 최대 1,198초다. 가장 오래 걸린 기사도 1,800초 안에 끝났다. 이 표본에는 실패한 시도의 시간이 없으므로, 수집을 시작한 뒤 위 두 조회로 다시 확인한다.

## 파일

| 파일 | 내용 |
| --- | --- |
| `poller/main.py` | 반복문, 실패 처리, SIGTERM 처리, `--file` 모드, 백엔드 팩토리 |
| `poller/breaker.py` | 기사가 계속 실패하면 수신을 멈추는 서킷 브레이커, `poller_paused`와 `poller_resumed` 로그 |
| `poller/backend.py` | `SummaryBackend` 추상 클래스와 `LlamaServerBackend`·`OpenRouterBackend` 구현 |
| `poller/claude_backend.py` | Claude Messages API용 `ClaudeBackend`. 요청과 응답을 위 백엔드와 같은 형식으로 변환한다. `LLM_BACKEND=claude`일 때만 불러온다 |
| `poller/lambda_handler.py` | SQS 이벤트 소스 매핑용 AWS Lambda 핸들러 (`ReportBatchItemFailures`, SSM 키 조회) |
| `poller/fallback_toggle.py` | CloudWatch 알람 상태 변경 이벤트에 맞춰 메인 큐 fallback 이벤트 소스 매핑을 켜고 끄는 standalone Lambda 핸들러 |
| `poller/message.py` | `common/`의 두 스키마로 메시지를 검증한다 |
| `poller/summarize.py` | 프롬프트, 토큰 수 맞추기, 백엔드 호출, 3단계 검증·재생성 루프 |
| `poller/errors.py` | 유형별 예외와 단계(`stage`), 오류 코드(`error_code`) 분류. 요약 Lambda와 함께 쓴다 |
| `poller/logs.py` | JSON 한 줄 로그, 비밀 값 마스킹, 로그 파일 회전 |
| `poller/impacts.py` | 검증을 마친 요약 다음에 직군별 영향 한 줄을 만드는 요청, 규칙 검사 |
| `poller/terms.py` | 직군별 영향 다음에 요약문의 전문 용어 후보 추출·필터링·풀이를 만드는 요청, 규칙 검사 |
| `poller/verify.py` | 원문 인용 대조(`strict`/`soft`), `JevVerifier`, 재생성 피드백, `best-of-3` 선택 |
| `scripts/redrive-dlq.sh` | DLQ에서 스키마에 맞는 기사만 골라 메인 큐로 한 번에 최대 3건씩(기본값) 되돌리는 운영 스크립트. 이미지에는 넣지 않는다(아래 "DLQ의 기사를 메인 큐로 되돌리기") |
| `pyproject.toml` | 의존성(`dependencies`)과 테스트용 의존성(`dev` 그룹), pytest 설정 |
| `uv.lock` | uv가 만든 lock 파일. 간접 의존성까지 버전과 해시를 고정한다 |
| `Dockerfile` | `summary-pipeline/`을 빌드 컨텍스트로 쓴다. 스키마 파일을 같이 넣기 위해서다. `uv.lock` 그대로 설치하고 `dev` 그룹은 넣지 않는다. uv는 빌드 단계에서만 쓰고 최종 이미지에는 넣지 않는다 |
| `Dockerfile.lambda` | `public.ecr.aws/lambda/python:3.13` 기반 컨테이너 이미지 Lambda용 Dockerfile (`poller.lambda_handler.handler`) |
| `tests/` | pytest 테스트. 가짜 SQS 클라이언트와 가짜 모델 서버로 돌아서 AWS와 GPU가 필요 없다 |
| `model-eval/` | 요약 모델 비교 스크립트. 큐의 기사를 요약기와 같은 프롬프트로 OpenRouter 모델이나 로컬 llama-server에 보내 결과를 비교한다. 이미지에는 넣지 않는다([`model-eval/README.md`](model-eval/README.md)) |

## 환경 변수

| 변수 | 기본값 | 내용 |
| --- | --- | --- |
| `LLM_BACKEND` | `llama-server` | 백엔드 종류 (`llama-server`, `openrouter`, `claude`) |
| `LLM_BASE_URL` | `http://localhost:8000` (OpenRouter: `https://openrouter.ai/api`) | 모델 서버 주소. `/v1`은 붙이지 않는다. Claude 백엔드는 이 값을 읽지 않는다. 예전 이름 `VLLM_BASE_URL`도 받지만 경고를 남긴다 |
| `LLM_MODEL` | `llama-server`: 서버 조회, OpenRouter: `google/gemma-4-26b-a4b-it`, Claude: 없음(필수) | 모델 이름. `llama-server`에서 비우면 `/v1/models`의 첫 모델(`--alias`)을 쓴다. 예전 이름 `VLLM_MODEL`도 받는다 |
| `LLM_CONTEXT_SIZE` | OpenRouter: `262144`, Claude: `1000000` | 요청당 컨텍스트 상한. `llama-server`는 `/props`의 `n_ctx`를 쓴다 |
| `LLM_PROVIDER_ORDER` | `primeintellect/flex,coreweave/bf16` | OpenRouter 백엔드에서 우선·제한할 공급자 슬러그 목록(쉼표 구분). 빈 문자열이면 라우팅 지정을 뺀다 |
| `LLM_PROVIDER_ALLOW_FALLBACKS` | `true` | OpenRouter `provider.allow_fallbacks` |
| `LLM_TIMEOUT_SECONDS` | `llama-server`: `600`, OpenRouter: `180`, Claude: `600` | 모델 서버 요청 하나의 시간 제한(초). OpenRouter와 Claude는 429·5xx 일시 오류를 마감 시간 안에서 재시도한다 |
| `OPENROUTER_API_KEY` | (`JevVerifier` 및 OpenRouter 필수) | OpenRouter API 키. Lambda에서는 `OPENROUTER_API_KEY_PARAMETER`로 SSM SecureString 파라미터를 대신 지정한다 |
| `LLM_EFFORT` | `medium` | Claude 백엔드에서 요약 요청의 effort(`low`, `medium`, `high`, `xhigh`, `max`). 높을수록 thinking이 길어지고 비용이 는다 |
| `ANTHROPIC_API_KEY` | (Claude 백엔드 필수) | Claude Console API 키. 다른 백엔드에서는 없어도 된다 |
| `SUMMARY_MAX_TOKENS` | `8192` (Claude: `16000`) | 요약 출력의 최대 토큰 수. thinking 토큰을 포함한다. thinking 상한보다 답(JSON, 최대 약 1,500토큰)이 들어갈 만큼 커야 한다 |
| `SUMMARY_THINKING` | `on` | `off`(또는 `false`, `0`, `no`)면 thinking을 끈다 |
| `SUMMARY_THINKING_BUDGET` | `6144` | 요청 하나의 thinking 토큰 상한. 끝나지 않는 thinking을 막는 용도. Claude 백엔드에서는 효과가 없다 |
| `SUMMARY_IMPACTS` | `on` | `off`(또는 `false`, `0`, `no`)면 직군별 영향(`impacts`)을 만들지 않는다 |
| `SUMMARY_TERMS` | `on` | `off`(또는 `false`, `0`, `no`)면 용어 풀이(`terms`)를 만들지 않는다 |
| `SUMMARY_DEADLINE_SECONDS` | `1500` | 기사 1건당 전체 검증·재생성 마감 시간(초). SQS `visibility_timeout`(1800초) 초과 방지 |
| `OPENROUTER_API_KEY` | (필수) | `JevVerifier`가 OpenRouter Decisions API를 호출할 때 쓰는 API 키 |
| `VERIFIER_MODEL` | `typesafe/jev-1.14` | OpenRouter Decisions 검증 모델 ID |
| `VERIFIER_URL` | `https://openrouter.ai/api/alpha/decisions` | OpenRouter Decisions API 엔드포인트 |
| `VERIFIER_TIMEOUT_SECONDS` | `45` | 검증 API 요청 시간 제한(초) |
| `NEWS_QUEUE_NAME` | `scrolit-dev-news-crawled` | 받는 큐 |
| `SUMMARIZED_QUEUE_NAME` | `scrolit-dev-news-summarized` | 결과를 보내는 큐 |
| `AWS_REGION` | `ap-northeast-2` | |
| `APP_ENV` | `dev` | 로그의 `environment` 값 |
| `POLLER_LOG_DIR` | (없음, compose: `/var/log/scrolit/poller`) | 로그 파일을 쓸 디렉터리. 비우면 stderr에만 쓴다 |
| `POLLER_LOG_MAX_BYTES` | `10485760` | 로그 파일 하나의 최대 크기. 넘으면 새 파일을 연다 |
| `POLLER_LOG_MAX_FILES` | `5` | 남겨 둘 로그 파일 수 |

AWS 자격증명은 `scrolit-dev-poller` 사용자의 키를 쓴다. 발급 방법은 `infra/dev/README.md`의 "액세스 키 발급"에 있다. `compose.yml`은 `~/.aws`를 읽기 전용으로 마운트하고 `AWS_PROFILE=scrolit-poller`를 쓴다. 프로필 이름이 다르면 `POLLER_AWS_PROFILE`로 바꾼다.

## 실행

`summary-pipeline/`에서 모델 서버와 요약기를 함께 띄운다. 모델 파일을 먼저 호스트에 받아 둔다(`llm/RUN_GUIDE.md`의 "모델 파일 받기"). 모델 서버는 모델을 불러오는 데 수십 초 걸리고, 그동안 요약기는 `/health`가 될 때까지 기다린다.

```bash
cd summary-pipeline
docker compose up -d
docker compose logs -f poller
```

모델 서버의 compose 서비스 이름이 `vllm`에서 `llm`으로 바뀌었다(2026-12-01). 예전 설정으로 만든 `vllm` 컨테이너가 남아 있으면 `docker compose up -d --remove-orphans`로 함께 정리한다.

다른 터미널에서 테스트 메시지를 보낸다(관리자 프로필 필요, `crawler/README.md` 참고).

```bash
AWS_PROFILE=<관리자 프로필> crawler/send-test-message.sh crawler/samples/short-ko.txt
```

결과는 `news-summarized` 큐에 쌓인다. 받는 쪽이 아직 없으므로 확인은 직접 받아 본다(관리자 프로필).

```bash
aws sqs receive-message --queue-url "$(aws sqs get-queue-url --queue-name scrolit-dev-news-summarized --query QueueUrl --output text)" \
  --query 'Messages[0].Body' --output text | jq '{summary, summarization}'
```

받은 메시지는 visibility timeout(5분)이 지나면 다시 보인다. 지우지 않으면 큐에 남는다.

### SQS 없이 요약만 확인

`--file`은 메시지 파일 하나를 요약해 결과 메시지를 출력한다. AWS 자격증명이 필요 없다.

```bash
crawler/send-test-message.sh -n crawler/samples/short-en.txt > /tmp/msg.json
docker run --rm --network host -v /tmp/msg.json:/msg.json:ro scrolit-poller:latest python -m poller --file /msg.json
```

이미지를 빌드하지 않고 로컬에서 바로 실행할 수도 있다(아래 "의존성" 참고). 모델 서버가 `localhost:8000`에 떠 있어야 한다.

```bash
cd summary-pipeline/poller
uv run python -m poller --file /tmp/msg.json
```

### OpenRouter 백엔드 및 fallback Lambda 실행

OpenRouter 백엔드(`LLM_BACKEND=openrouter`)는 컨테이너로 직접 실행하거나 AWS Lambda로 실행한다.

- **컨테이너로 직접 실행** (`LLM_BACKEND=openrouter` 또는 다른 `llama-server`):

```bash
docker run -d --name poller-openrouter \
  -e LLM_BACKEND=openrouter \
  -e OPENROUTER_API_KEY -e AWS_PROFILE=scrolit-poller -e AWS_REGION=ap-northeast-2 \
  -v ~/.aws:/root/.aws:ro scrolit-poller:latest
```

- **AWS Lambda 컨테이너 이미지로 실행** (`Dockerfile.lambda`, `infra/dev/summarizer.tf`):
  - `summary-pipeline/`에서 빌드한다(`docker build --platform linux/amd64 --provenance=false -f poller/Dockerfile.lambda -t scrolit-summarizer-lambda:latest .`).
  - 메인 큐(`scrolit-dev-news-crawled`) SQS 이벤트 소스 매핑은 기본값이 꺼짐(`enabled = false`)이고 `batch_size = 1`, `ReportBatchItemFailures`로 동작한다.
  - 메인 큐 fallback 자동 전환은 히스테리시스 ON/OFF 알람 두 개(`scrolit-dev-summarizer-fallback-on`: `ApproximateNumberOfMessagesVisible >= 40`, `300s` 주기 2회 연속 / `scrolit-dev-summarizer-fallback-off`: `<= 20`, `60s` 주기 1회)의 `ALARM` 전이 이벤트를 EventBridge와 `fallback_toggle.py` Lambda로 받아 fallback 매핑(`maximum_concurrency = 2`)을 켜고 끈다. 피크 초과분만 OpenRouter로 처리하고 ~20건은 남겨 로컬 GPU가 계속 동작하게 둔다(`summarizer_fallback_auto_toggle_enabled` 기본값 `false`).
  - OpenRouter API 키는 SSM SecureString 파라미터(`OPENROUTER_API_KEY_PARAMETER`)에서 실행 환경당 한 번 읽어 온다.

### Claude 백엔드

`LLM_BACKEND=claude`로 켜고 `LLM_MODEL`과 `ANTHROPIC_API_KEY`를 함께 준다. 모델마다 가격이 최대 40배 달라서 기본 모델을 두지 않았다. Jev 검증은 그대로 OpenRouter를 쓰므로 `OPENROUTER_API_KEY`도 필요하다.

| `LLM_MODEL` | 100만 토큰당 가격, 입력 / 출력 (2026-12-22 확인) |
| --- | --- |
| `claude-opus-5-6` | $4 / $20 |
| `claude-sonnet-5-6` | $2 / $10 |
| `claude-haiku-5-5` | $0.10 / $0.50 (프롬프트가 10만 토큰을 넘는 요청은 $0.50 / $2.50) |

- **temperature를 보내지 않는다.** 현재 Claude 모델이 받지 않는 값이다. 그래서 1~3차 시도의 온도 차이는 없고, 3차에서 원문 대조 기준만 `soft`로 바뀐다.
- **thinking은 토큰 상한 대신 `LLM_EFFORT`로 조절한다.** Opus 5.6과 Sonnet 5.6은 thinking을 끌 수 없다. thinking 없이 보내던 요청(직군별 영향, 용어 풀이, `SUMMARY_THINKING=off`일 때의 요약)은 `low`로 보낸다.
- **thinking도 `max_tokens`에 들어간다.** 요약은 기본값을 16,000으로 늘렸다. 직군별 영향과 용어 풀이는 답만 계산한 상한(384~1,536)을 쓰므로 백엔드가 8,192로 올려 보낸다. 상한일 뿐이고 요금은 실제로 쓴 토큰만큼 나온다.
- **출력 스키마는 복사본을 변환해 보낸다.** Claude의 structured outputs는 `maxItems`를 거부하고 `maxLength`를 지키지 않는다. 이런 제한은 설명 문구로 옮기고, 실제 검사는 응답을 받은 뒤 원래 스키마로 한다. 길이를 넘긴 응답은 실패한 시도가 된다.
- **정상 종료(`end_turn`)만 성공으로 본다.** 거절(`refusal`), 출력 상한, 스키마 불일치는 모두 실패한 시도다. 결과에 적는 모델 이름이 틀리지 않도록, 거절 시 다른 모델로 넘기는 서버 기능(fallbacks)은 켜지 않았다.
- **재시도까지 합쳐 `LLM_TIMEOUT_SECONDS` 안에서 끝낸다.** 408, 409, 429, 5xx와 연결 오류를 최대 3번 다시 시도한다. 기다리면 마감을 넘기는 경우에는 바로 실패한다.
- **크레딧이 떨어지거나 키가 틀리면 첫 실패에서 수신을 멈춘다**([동작](#계속-실패하면-수신을-멈춘다)). Console에서 직접 정한 지출 한도(400)나 등급별 월 한도(429)에 닿으면 서로 다른 메시지 6건이 연달아 실패한 뒤 멈춘다. 로그의 `Claude API HTTP 4xx`에서 원인을 확인한다.
- 본문 토큰 수는 글자 수로 넉넉하게 추정한다. 실측값이 아니다.
- `compose.yml`은 `LLM_BACKEND`, `LLM_MODEL`, `LLM_EFFORT`, `ANTHROPIC_API_KEY`가 셸이나 `.env`에 있을 때만 컨테이너에 넘긴다. 없으면 전과 같이 llama-server를 쓴다.
- Lambda 핸들러는 Anthropic 키를 SSM에서 읽지 않는다. Lambda에서 쓰려면 추가 작업이 필요하다.

[`../compose.claude.yml`](../compose.claude.yml)은 `compose.yml`에 겹쳐 쓰는 Claude용 설정이다. poller를 Claude 백엔드로 바꾸고 로컬 모델 서버 없이 띄운다. `ANTHROPIC_API_KEY`는 `summary-pipeline/.env`나 셸에 넣는다. 모델은 `claude-sonnet-5-6`이고 `LLM_MODEL`로 바꾼다.

```bash
cd summary-pipeline
docker compose -f compose.yml -f compose.claude.yml up -d poller

# 쌓인 기사가 많을 때 여러 개를 띄운다. 끝나면 --scale poller=1로 줄인다
docker compose -f compose.yml -f compose.claude.yml up -d --no-recreate --scale poller=4 poller

# 로컬 모델로 되돌린다 (LLM_BACKEND와 LLM_MODEL이 셸이나 .env에 없어야 한다)
docker compose up -d poller
```

이미 떠 있는 `llm` 컨테이너는 그대로 남는다. `docker compose config`는 API 키를 그대로 출력하므로 결과를 공유하지 않는다.

기사 몇 건으로 먼저 시험한다. `model-eval/try_claude.py`는 저장한 기사 파일을 요약기와 같은 과정(요약, 검증, 직군별 영향, 용어 풀이)으로 처리하고 SQS는 쓰지 않는다. `--spend`가 없으면 파일만 검사하고 아무것도 보내지 않는다.

```bash
cd summary-pipeline/poller
uv run python model-eval/try_claude.py --articles /tmp/eval/articles --out /tmp/eval/claude --model claude-haiku-5-5

read -rs ANTHROPIC_API_KEY && export ANTHROPIC_API_KEY    # 셸 기록에 남기지 않는다
read -rs OPENROUTER_API_KEY && export OPENROUTER_API_KEY
uv run python model-eval/try_claude.py --articles /tmp/eval/articles --out /tmp/eval/claude --model claude-haiku-5-5 \
    --limit 3 --max-usd 1 --spend
```

기사마다 통과 여부, 시도 횟수, 토큰 수, 예상 비용을 출력하고 결과 메시지를 `--out`에 저장한다. 자세한 내용은 [`model-eval/README.md`](model-eval/README.md)에 있다.

### DLQ의 기사를 메인 큐로 되돌리기

요약기가 한동안 실패해(예: Jev API 키 만료) 기사가 DLQ로 넘어갔으면 `scripts/redrive-dlq.sh`로 되돌린다. 이 DLQ(`scrolit-dev-news-crawled-dlq`)에는 크롤러가 잘린 기사를 직접 넣기도 하고, DLQ를 나누기 전에 저장에 실패한 요약 결과가 남아 있을 수도 있으므로 SQS 기본 redrive로 통째로 옮기지 않는다.

```bash
cd summary-pipeline/poller/scripts
./redrive-dlq.sh -n            # 먼저 dry run: 10건을 검사만 하고 결과를 보여 준 뒤 되돌려 놓는다
./redrive-dlq.sh -n --max 100  # 더 많이 검사
./redrive-dlq.sh --max 3       # 실제로 3건만 옮겨 보기
./redrive-dlq.sh               # 21시(KST)가 되거나 옮길 기사가 없을 때까지
```

- **고르는 기준:** `scrolit-poller` 이미지 안에서 `parse_crawled()`로 검사하므로 요약기가 받는 기준과 같다. `content.truncated`인 기사(크롤러가 일부러 DLQ로 보낸 것)와 스키마에 맞지 않는 메시지는 건너뛴다. 건너뛴 메시지는 DLQ에서 11시간 숨기고 `skipped.tsv`에 적는다(SQS는 받은 뒤 총 12시간까지만 숨길 수 있다). 숨기기에 실패해도 멈추지 않는다.
- **속도:** 메인 큐가 비어 있을 때(대기, 처리 중, 지연 합계가 `--max-busy` 이하, 기본 0)만 `--batch`건(기본 3)을 옮기고 요약기가 모두 끝내기를 기다린다. 그래서 새 기사는 길어야 기사 `--batch`건 처리 시간만큼만 기다린다. 잘려서 건너뛴 기사는 배치 개수에 들어가지 않는다. `--hours`(기본 `9-21`, KST) 밖에서는 멈춘다.
- **보내고 나서 지운다.** 보내기에 실패하면 DLQ에 남는다. 보낸 뒤 지우기에 실패하면 두 큐에 모두 있게 되므로 멈추고 로그를 남긴다(저장 단계가 `article_id`로 중복을 버린다).
- **다시 돌아오면 멈춘다.** 옮긴 기사가 한 번 실행에서 `--max-returned`(기본 3)건 DLQ로 돌아오면 요약기가 다시 실패하는 것으로 보고 `halted` 파일을 남긴다. 원인을 고친 뒤 파일을 지워야 다시 실행된다.
- 상태는 `~/.local/state/scrolit-redrive-dlq/`(`moved.tsv`, `skipped.tsv`, `halted`, `lock`)에 둔다. 한 번에 하나만 돌므로 cron으로 자주 띄워도 된다.

```cron
*/10 0-11 * * * /path/to/summary-pipeline/poller/scripts/redrive-dlq.sh >> $HOME/.local/state/scrolit-redrive-dlq/run.log 2>&1
```

- cron은 서버 시간대로 시각을 읽는다. 위 `0-11`은 UTC 서버에서 09:00~20:50 KST다. 스크립트도 `--hours`를 KST로 따로 확인한다.

- poller와 operator 사용자는 DLQ를 읽을 수 없으므로 관리자 자격증명으로 실행한다. aws CLI v2, jq, flock, docker와 `scrolit-poller` 이미지가 필요하다.

## 의존성

의존성은 [uv](https://docs.astral.sh/uv/)로 관리한다. `pyproject.toml`에 직접 쓰는 패키지를 적고, `uv.lock`이 간접 의존성(`botocore`, `urllib3` 등)까지 고정한다. 같은 커밋이면 언제 설치해도 같은 버전이 들어간다.

```bash
cd summary-pipeline/poller
uv sync            # .venv를 만들고 uv.lock대로 설치 (dev 그룹 포함)
uv run pytest      # .venv 안에서 실행
```

- 패키지를 추가하거나 버전을 바꾸면 `pyproject.toml`을 고친 뒤 `uv lock`을 실행하고, `uv.lock`도 함께 커밋한다.
- `.venv`는 uv가 안에 `.gitignore`(`*`)를 만들어 두므로 git에 잡히지 않는다.
- 컨테이너 이미지는 `uv sync --locked --no-dev`로 설치한다. `--locked`는 `uv.lock`이 `pyproject.toml`과 맞지 않으면 빌드를 실패시키는 옵션이고, `--no-dev`는 pytest를 빼는 옵션이다.
- 설치는 builder 스테이지에서 하고, 최종 이미지에는 `.venv`만 복사한다. 최종 이미지에는 uv가 없으므로 `uv run` 대신 `PATH`에 넣은 `.venv`의 `python`으로 실행한다.

## 테스트

`poller/` 디렉터리에서 실행한다. AWS 자격증명, 모델 서버, GPU가 없어도 된다.

```bash
cd summary-pipeline/poller
uv run pytest
```

`uv run`은 `.venv`가 없거나 `uv.lock`과 다르면 먼저 맞춘 뒤 실행한다.

| 파일 | 확인하는 것 |
| --- | --- |
| `tests/test_message.py` | 크롤링 메시지와 결과 메시지의 스키마 검증. 형식이 잘못된 메시지는 `InvalidMessage`, 결과가 스키마에 맞지 않으면 `ValueError` |
| `tests/test_summarize.py` | `httpx.MockTransport`로 만든 가짜 llama-server에 대한 요청. 토큰 예산 경계(30464는 요약, 30465는 거부), 요청당 컨텍스트가 8192일 때의 예산, 본문을 `content` 키로 보내는지, 컨텍스트 크기와 모델 이름을 한 번만 묻는지, `finish_reason`, `/health` |
| `tests/test_impacts.py` | 직군별 영향 요청 본문(thinking 끔, 출력 스키마), 원문에 없는 용어나 다른 직군과 같은 문장을 쓴 줄은 빠짐, 일반 용어(API, AI 등)는 허용, 요청이 실패해도 영향 없이 결과를 발행함 |
| `tests/test_terms.py` | 용어 3단계 요청(후보 추출·필터링·풀이 생성, thinking 끔, 출력 스키마), `name`·`expansion` 병합, 빈 후보·전부 탈락 조기 종료, 긴 후보 축약, 미승인·미등장·흔한 단어·반복 제거, 타임아웃·실패 시 용어 없이 발행함 |
| `tests/test_main.py` | 가짜 SQS 클라이언트로 `handle()`과 `run()`이 부르는 SQS 호출과 그 순서. 성공 시 전송 후 삭제, 실패 종류별 visibility 값(0, 30·60·120, 30), 모델 서버가 응답하지 않을 때 수신하지 않음, SQS 수신과 삭제가 실패해도 반복이 이어짐, 그 밖의 예외는 그대로 전달됨, 종료 신호, 예전 환경 변수 이름(`VLLM_BASE_URL`)으로도 설정을 읽음 |
| `tests/test_breaker.py` | 가짜 시계로 본 서킷 브레이커. 키와 크레딧 오류는 첫 실패에서, 나머지는 서로 다른 메시지 6건째에 멈추는지, 쉬는 동안 받지 않고 한 건씩만 시험하는지, 5분에서 60분까지 늘고 성공하면 초기화되는지, `poller_paused` 간격, 쉬는 중의 SIGTERM |
| `tests/test_failure_logs.py` | 실패 종류마다 `poller_failure`가 한 줄인지, 단계와 오류 코드, 기존 재시도, 정상 처리 로그, `/health`와 수신 오류 로그, Metric Filter 패턴의 상호 배타성과 `runtime_errors.tf`와의 일치 |
| `tests/test_logs.py` | JSON 한 줄 형식, 비밀 값 마스킹, 이름을 바꾸지 않는 파일 회전, 재시작 후 이어 쓰기 |
| `tests/test_backend.py` | `LlamaServerBackend`·`OpenRouterBackend` 요청 형식, 토큰 예산·사고(thinking) 추적, retry/백엔드 분기 |
| `tests/test_claude_backend.py` | 가짜 전송 계층을 붙인 Anthropic SDK로 `ClaudeBackend`의 요청과 스키마 변환, 종료 이유 처리, 오류 변환, 재시도와 마감 시간, 환경 변수 선택, 모델이나 키가 없을 때의 오류 |
| `tests/test_try_claude.py` | `model-eval/try_claude.py`가 `--spend` 없이는 아무것도 보내지 않는지, 기사별 집계와 비용 계산, `--max-usd`에서 멈추는지 |
| `tests/test_lambda_handler.py` | `lambda_handler`의 `ReportBatchItemFailures`, SSM 키 조회/`"unset"` 거부, 잔여 시간 기반 timeout 상한 |
| `tests/test_lambda_logs.py` | 실패한 메시지마다 `summarizer_failure`가 한 줄인지, 생성과 검증 401 구분, 줄바꿈, SSM 키 마스킹, Metric Filter 패턴의 상호 배타성 |
| `tests/test_fallback_toggle.py` | `fallback_toggle`의 히스테리시스 ON/OFF `ALARM` 매핑 토글, 상태별 멱등 skip, `OK`/`INSUFFICIENT_DATA`/미등록 알람 무시, `ResourceInUseException` 전파, ZIP 루트 단독 import |

실제 SQS 호출(파라미터 이름, IAM 권한, DLQ 이동)은 이 테스트로 확인되지 않는다. 그 부분은 위 "실행"의 연동 테스트로 확인한다.

## 확인한 것 (2026-12-01, RTX 3070 8GB, llama-server, `gemma-4-26B-A4B-it` QAT Q4_0)

- `--file` 모드로 짧은 샘플(영문 894자)을 요약해 스키마를 통과했다. 기사 1건(입력 약 300~520토큰)에 7~10초 걸렸다.
- 한국어 79,000자(샘플을 반복한 글)는 37,439토큰이라 당시 예산(31,232, 스키마 v1 기준)을 넘어 요약하지 않았다. 스키마 v2의 예산은 30,464다. 글자당 약 2.1자로, 한국어 8만 자는 약 37,900토큰이다.
- 예전 환경 변수 이름(`VLLM_BASE_URL`)으로 띄우면 경고를 남기고 그대로 동작한다.

## 확인한 것 (2026-10-25, RTX 3070 8GB, `Qwen/Qwen3.5-2B`)

- 짧은 샘플 두 개(영문 894자, 한국어 478자): 1건에 2~3초. 각 10번씩 20번 요약해 모두 스키마를 통과했다.
- 한국어 22,501자: 10,610 토큰으로 요약됐다. 한국어 8만 자: 33,333 토큰이라 예산(31,231)을 넘어 요약하지 않았다(2026-10-26).
- 가짜 SQS 클라이언트로 실패 처리 확인: 성공하면 전송 후 삭제, 잘못된 메시지는 visibility 0, 요약 실패는 받은 횟수에 따라 30초·60초, 결과 전송 실패는 30초, 컨텍스트를 넘는 본문은 visibility 0.
- 요약 품질은 아직 다듬지 않았다. 띄어쓰기가 어색하고("1 MiB 로"), 드물게 다른 언어 글자가 섞인다.
