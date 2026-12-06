# 요약기 (poller)

`scrolit-dev-news-crawled` 큐에서 크롤링 메시지를 받아 요약 모델 서버(llama.cpp `llama-server`, [`../llm/`](../llm/RUN_GUIDE.md))로 요약하고, 결과를 `scrolit-dev-news-summarized` 큐에 보낸다. 결과를 DB에 저장하는 쪽(Lambda 예정)은 아직 없다. 메시지 형식은 [`../common/README.md`](../common/README.md)에 있다.

## 처리 흐름

```
반복:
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
- **요약 전에 중복을 확인하지 않는다.** 요약기는 DB를 볼 수 없다. 같은 기사가 두 번 오면 요약도 두 번 하고, 저장하는 쪽이 `article_id` UNIQUE 조건으로 하나를 버린다.
- **결과를 보낸 뒤에 원래 메시지를 지운다.** 삭제가 실패하면 같은 기사가 다시 요약될 뿐 결과가 사라지지는 않는다.
- **SQS 호출이 실패해도 멈추지 않는다.** boto3는 네트워크 오류나 일시적인 AWS 오류를 몇 번 다시 시도한 뒤에도 실패하면 예외를 던진다(기본 `legacy` 재시도, 연결이 안 되면 약 10초 뒤). `run()`은 SQS 예외(`BotoCoreError`, `ClientError`)를 잡아 로그를 남기고 10초 뒤 다시 받는다. 처리 중이던 메시지는 visibility timeout이 지나면 다시 보이므로 잃어버리지 않는다. 그 밖의 예외로 프로세스가 끝나면 `compose.yml`의 `restart: unless-stopped`가 다시 띄운다.
- **SIGTERM을 받으면 처리 중인 메시지를 마치고 끝낸다.** `docker compose stop`은 2분을 기다리도록 설정했다(`compose.yml`의 `stop_grace_period`).
- 한 번에 1건씩 처리한다. 처리량이 필요해지면 모델 서버의 동시 처리 슬롯(`--parallel`)을 늘리고 요약기를 그 수만큼 띄운다. 슬롯을 늘리면 요청 하나가 쓸 수 있는 컨텍스트가 줄어든다(아래 "요약 방식").

### 3단계 요약 검증과 재생성 (#53)

요약기는 스키마 v3부터 기사 1건당 최대 3회까지 요약과 검증을 반복한다(`0.2 strict → 0.2 strict → 0.5 soft`).

1. **근거 원문 대조 (`verify.py`)**: 1·2차(`strict`)는 줄 시작 불릿 제거·따옴표 통일·공백 축소·소문자화 뒤 원문 제목/본문에 연속으로 포함되는지 확인한다. 3차(`soft`)는 `...` 연결과 `rules.py` 기반 미등장 수치·고유명사를 차단한 채 600자 연속 구간 내 70%·전체 75% 토큰 일치를 허용한다.
2. **규칙 검사 (`rules.py`)**: `key_points[].text`의 숫자, 단위, 버전, 식별자, 미등장 영문 표기를 추출해 `verification.lines[].rule`과 로그에 남기고, 실패 시 재생성 피드백에도 넣는다.
3. **Jev 검증 (`JevVerifier`)**: OpenRouter Decisions API(`typesafe/jev-1.14`)를 기사당 1회 호출해 3줄 각각의 근거 충족 점수(`0~1`, 통과 기준 `>= 0.5`)를 받는다. 미래 예측·계획·주장이 완료형 명사구로 압축된 경우도 차단한다.
4. **`best-of-3` 발행**: 3차까지 모든 줄을 통과하지 못해도 유효한 JSON이 하나라도 있으면 보류하지 않고, 1~3차 중 통과 줄 수·유효 평균 점수(`quote_match == "mismatch"`인 줄은 `0.5` 감점, 저장 점수는 원본 유지)·`strict` 일치 수가 가장 높은 시도를 `verification.status = "unverified"`로 발행한다. 3회 모두 JSON 생성·스키마에 실패하거나 검증기 호출이 실패할 때만 SQS 재시도로 돌린다. 기사 1건당 전체 처리 마감은 `SUMMARY_DEADLINE_SECONDS`(기본 1,500초)로 제한해 SQS `visibility_timeout`(1,800초) 안에 전송·삭제까지 끝나도록 한다.

## 요약 방식

- 모델 서버의 OpenAI 호환 HTTP API(`/v1/chat/completions`)를 `httpx`로 직접 부른다. API는 [llama-server 문서](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)를 참고했다. 2026-12-01까지는 vLLM(`Qwen/Qwen3.5-2B`)을 썼다.
- 출력 형식은 `common/news-summarized-message.schema.json`의 `summary` 부분을 `response_format`(JSON schema)으로 넘겨 강제한다. 모델이 자유 형식으로 쓰고 그것을 파싱하는 것보다 안정적이다.
- 스키마 v3부터 모델은 한 번의 호출로 카테고리(`category`, 7개 코드 중 하나)와 요약 줄마다 원문 발췌(`key_points[].evidence`, 1~3개)를 함께 낸다. 근거는 번역하지 않고 원문 언어 그대로 옮기게 한다. 분류 기준과 구체적 수치·기술명·시제 표지 규칙은 `SYSTEM_PROMPT`에 있다.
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

## 파일

| 파일 | 내용 |
| --- | --- |
| `poller/main.py` | 반복문, 실패 처리, SIGTERM 처리, `--file` 모드 |
| `poller/message.py` | `common/`의 두 스키마로 메시지를 검증한다 |
| `poller/summarize.py` | 프롬프트, 토큰 수 맞추기, 모델 서버 호출, 3단계 검증·재생성 루프 |
| `poller/verify.py` | 원문 인용 대조(`strict`/`soft`), `JevVerifier`, 재생성 피드백, `best-of-3` 선택 |
| `move_to_backlog.py` | 메인 큐에 밀린 기사를 백로그 큐로 옮기는 운영 스크립트. 이미지에는 넣지 않는다(아래 "밀린 기사를 백로그 큐로 옮기기") |
| `pyproject.toml` | 의존성(`dependencies`)과 테스트용 의존성(`dev` 그룹), pytest 설정 |
| `uv.lock` | uv가 만든 lock 파일. 간접 의존성까지 버전과 해시를 고정한다 |
| `Dockerfile` | `summary-pipeline/`을 빌드 컨텍스트로 쓴다. 스키마 파일을 같이 넣기 위해서다. `uv.lock` 그대로 설치하고 `dev` 그룹은 넣지 않는다. uv는 빌드 단계에서만 쓰고 최종 이미지에는 넣지 않는다 |
| `tests/` | pytest 테스트. 가짜 SQS 클라이언트와 가짜 모델 서버로 돌아서 AWS와 GPU가 필요 없다 |
| `model-eval/` | 요약 모델 비교 스크립트. 큐의 기사를 요약기와 같은 프롬프트로 OpenRouter 모델이나 로컬 llama-server에 보내 결과를 비교한다. 이미지에는 넣지 않는다([`model-eval/README.md`](model-eval/README.md)) |

## 환경 변수

| 변수 | 기본값 | 내용 |
| --- | --- | --- |
| `LLM_BASE_URL` | `http://localhost:8000` | 모델 서버 주소. `/v1`은 붙이지 않는다. 예전 이름 `VLLM_BASE_URL`도 받지만 경고를 남긴다 |
| `LLM_MODEL` | (서버에 물어봄) | 모델 이름. 비우면 `/v1/models`의 첫 모델(llama-server의 `--alias`)을 쓴다. 서버가 여러 모델을 내놓을 때만 지정할 의미가 있다. 예전 이름 `VLLM_MODEL`도 받는다 |
| `LLM_TIMEOUT_SECONDS` | `600` | 모델 서버 요청 하나의 시간 제한(초). 3만 토큰 입력은 지금 모델 서버 설정(`--n-cpu-moe 19`)에서 약 2분 40초 걸렸다(2026-12-01). 동시 처리를 늘리거나 모델 서버 설정을 바꾸면 다시 본다 |
| `SUMMARY_MAX_TOKENS` | `8192` | 요약 출력의 최대 토큰 수. thinking 토큰을 포함한다. thinking 상한보다 답(JSON, 최대 약 1,500토큰)이 들어갈 만큼 커야 한다 |
| `SUMMARY_THINKING` | `on` | `off`(또는 `false`, `0`, `no`)면 thinking을 끈다 |
| `SUMMARY_THINKING_BUDGET` | `6144` | 요청 하나의 thinking 토큰 상한. 끝나지 않는 thinking을 막는 용도 |
| `SUMMARY_DEADLINE_SECONDS` | `1500` | 기사 1건당 전체 검증·재생성 마감 시간(초). SQS `visibility_timeout`(1800초) 초과 방지 |
| `OPENROUTER_API_KEY` | (필수) | `JevVerifier`가 OpenRouter Decisions API를 호출할 때 쓰는 API 키 |
| `VERIFIER_MODEL` | `typesafe/jev-1.14` | OpenRouter Decisions 검증 모델 ID |
| `VERIFIER_URL` | `https://openrouter.ai/api/alpha/decisions` | OpenRouter Decisions API 엔드포인트 |
| `VERIFIER_TIMEOUT_SECONDS` | `45` | 검증 API 요청 시간 제한(초) |
| `NEWS_QUEUE_NAME` | `scrolit-dev-news-crawled` | 받는 큐 |
| `SUMMARIZED_QUEUE_NAME` | `scrolit-dev-news-summarized` | 결과를 보내는 큐 |
| `AWS_REGION` | `ap-northeast-2` | |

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

### 밀린 기사를 백로그 큐로 옮기기

요약기는 기사를 한 건씩 처리한다(thinking을 켜면 기사당 약 200초, 시간당 약 18건). 한 번에 수천 건이 몰리거나 요약기가 며칠 꺼져 있었으면, 밀린 기사를 `scrolit-dev-news-crawled-backlog`로 옮겨 메인 큐는 새 기사만 받게 한다. SQS 표준 큐는 순서를 보장하지 않아서, 그대로 두면 새 기사가 언제 요약될지 알 수 없다. 큐 설정과 알람은 `infra/dev/README.md`의 "뉴스 큐"에 있다.

```bash
cd summary-pipeline
docker compose stop poller                                        # 요약기가 쥔 메시지는 옮겨지지 않는다
(cd poller && uv run python move_to_backlog.py --limit 10)        # 관리자 자격증명. 먼저 몇 건만
(cd poller && uv run python move_to_backlog.py)                   # 지금 이전에 들어온 것 전부
docker compose start poller
```

- `--before 2026-12-06T12:00:00+09:00`로 기준 시각을 줄 수 있다. 기준 뒤에 들어온 메시지는 끝날 때까지 숨겼다가 다시 보이게 한다. 이때 받은 횟수가 1 늘어 DLQ까지 남은 시도가 하나 준다.
- 보내기는 한 건씩, 지우기는 10건씩 한다. 기사 본문이 커서 묶어 보내면 배치 크기 제한에 걸릴 수 있다. 5,649건에 약 2분 걸렸다(2026-12-06).
- 옮긴 메시지는 백로그 큐에 새로 들어간 메시지라 보존 기간 14일이 다시 시작된다.
- 보내기에 실패한 메시지는 메인 큐에 남는다. 보낸 뒤 지우기에 실패하면 두 큐에 모두 있게 되어 두 번 요약될 수 있으므로 로그(`delete failed`)를 확인한다. 실패가 있으면 종료 코드 1로 끝난다.

백로그는 같은 이미지를 받는 큐만 바꿔 따로 띄워 처리한다. 모델 서버가 다른 곳(다른 GPU 호스트, 클라우드 GPU)에 있으면 `LLM_BASE_URL`도 바꾼다. 모델 서버는 llama-server여야 한다(`/props`, `/tokenize`를 쓴다).

```bash
docker run -d --name poller-backlog \
  -e NEWS_QUEUE_NAME=scrolit-dev-news-crawled-backlog \
  -e LLM_BASE_URL=http://<모델 서버>:8000 \
  -e OPENROUTER_API_KEY -e AWS_PROFILE=scrolit-poller -e AWS_REGION=ap-northeast-2 \
  -v ~/.aws:/root/.aws:ro scrolit-poller:latest
```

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
| `tests/test_main.py` | 가짜 SQS 클라이언트로 `handle()`과 `run()`이 부르는 SQS 호출과 그 순서. 성공 시 전송 후 삭제, 실패 종류별 visibility 값(0, 30·60·120, 30), 모델 서버가 응답하지 않을 때 수신하지 않음, SQS 수신과 삭제가 실패해도 반복이 이어짐, 그 밖의 예외는 그대로 전달됨, 종료 신호, 예전 환경 변수 이름(`VLLM_BASE_URL`)으로도 설정을 읽음 |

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
