# 요약 모델 비교 스크립트

요약 모델을 바꾸기 전에, 실제 큐의 기사를 여러 모델로 요약해 결과를 비교한다. 프롬프트와 출력 스키마는 `poller/summarize.py`와 `poller/message.py`에서 그대로 가져오므로, 요약기와 같은 요청으로 비교할 수 있다. 모델은 OpenRouter로 호출하고, `--base-url`을 주면 로컬 llama-server처럼 다른 OpenAI 호환 서버로 호출한다.

| 파일 | 내용 |
| --- | --- |
| `pull_articles.py` | `scrolit-dev-news-crawled`에서 메시지를 받아 본문을 `<n>.json`으로 저장하고, 지우지 않고 바로 다시 보이게 돌려놓는다 |
| `compare_models.py` | 저장한 기사를 모델마다 요약하고, 응답 전체와 통과 여부를 모델과 기사별 JSON으로 저장한다. 요청 본문과 결과 메시지는 `poller/summarize.py`의 `request_body`, `build_result`로 만든다 |
| `try_claude.py` | 저장한 기사를 요약기의 실제 과정(`Summarizer`, 검증, 직군별 영향, 용어 풀이)으로 Claude에 보내고 통과 여부, 시도 횟수, 토큰 수, 예상 비용을 기사별로 보고한다. `--spend`를 줘야 유료 API를 호출한다 |
| `score_results.py` | `compare_models.py`의 결과를 채점한다. 처리 시간과 출력 토큰, 카테고리 정답률, 근거 문장이 원문에 있는 비율, 원문에 없는 숫자나 영문 단어가 든 요약 줄, 문장으로 끝나는 요약 줄, 다른 문자 체계 글자가 섞인 필드를 센다 |

## 실행

`summary-pipeline/poller/`에서 poller의 uv 환경으로 실행한다. 결과는 저장소 밖에 둔다.

```sh
cd summary-pipeline/poller
uv run python model-eval/pull_articles.py --out /tmp/eval/articles

export OPENROUTER_API_KEY=...   # 파일에 저장하지 않는다
uv run python model-eval/compare_models.py --articles /tmp/eval/articles --out /tmp/eval/results
uv run python model-eval/compare_models.py --articles /tmp/eval/articles --out /tmp/eval/results \
    --mode noreason --models qwen/qwen3.8-27b,thinkingmachines/inkling-2-mini
```

`--quantization bf16`(또는 `fp4`, `fp8`)을 주면 그 양자화로 서비스하는 공급자에게만 보낸다. 이 옵션이 없으면 OpenRouter가 요청마다 공급자를 고르므로, 한 번 실행한 결과에 bf16과 fp4 응답이 섞일 수 있다. 응답한 공급자는 결과 JSON의 `provider`에 남는다.

로컬 모델 서버로 비교하려면 `--base-url`에 서버 주소를 준다. 이때는 `OPENROUTER_API_KEY`가 필요 없고, `--mode noreason`과 `--quantization`은 OpenRouter 전용 옵션이라 효과가 없다. 지금 서버는 동시 처리 슬롯이 1개이므로 `--workers 1`로 보낸다.

```sh
uv run python model-eval/compare_models.py --articles /tmp/eval/articles --out /tmp/eval/local \
    --base-url http://localhost:8000 --models gemma-4-26b-a4b-it-qat-q4_0 --workers 1
```

무료 모델(`:free`)은 rate limit에 자주 걸리므로 `--workers 1`로 한 건씩 보낸다. 429를 받으면 15초, 30초, ... 간격으로 5번까지 다시 시도한다.

### Claude로 시험하기

명령은 [`../README.md`](../README.md)의 "Claude 백엔드"에 있다. `compare_models.py`와 달리 재생성과 Jev 검증까지 실행하므로 `ANTHROPIC_API_KEY`와 `OPENROUTER_API_KEY`가 모두 필요하다.

- `--limit`(기본 3)건까지만 처리하고, 예상 비용 합계가 `--max-usd`(기본 1달러)에 이르면 다음 기사를 시작하지 않는다. 처리 중인 기사는 끝까지 가므로 조금 넘을 수 있다.
- 비용은 응답의 토큰 수에 스크립트의 가격표(`PRICES`)를 곱한 추정치다. 실패한 시도와 직군별 영향, 용어 풀이 요청도 더한다. Jev 비용은 빠져 있고, 시간 초과나 오류로 토큰 수를 받지 못한 요청은 `calls_without_usage`로 개수만 센다. 실제 청구액은 Console에서 확인한다.
- `--effort low`처럼 effort를 바꿔 비교할 수 있다. 결과 파일 이름에는 모델만 들어가므로 `--out`을 다르게 준다.

## 주의할 점

- **기사를 받으면 수신 횟수가 1 오른다.** SQS에는 지우지 않고 보는 기능이 없다. 메시지를 지우지 않아도 `ApproximateReceiveCount`가 1 오르고, `maxReceiveCount`가 3이라 DLQ로 가기 전 재시도가 한 번 줄어든다. 같은 메시지로 여러 번 돌리지 말고, 한 번 받은 파일을 다시 쓴다.
- **`--mode same`은 요약기와 같은 요청 본문을 보낸다.** 다른 점은 `model`뿐이다. 다만 `chat_template_kwargs.enable_thinking`과 thinking 상한(`thinking_budget_tokens`, `reasoning_budget_message`)은 llama-server가 읽는 값이라 OpenRouter가 넘기지 않는다. 그래서 OpenRouter에서는 모델마다 추론 여부와 길이가 요약기와 다를 수 있다.
- **`--mode noreason`은 OpenRouter 방식으로 추론을 끈다.** `reasoning: {enabled: false}`를 더해 보낸다. 2026-12-05 전까지의 요약기(추론 끔)를 OpenRouter에서 재현하는 방식이다. 지금 요약기는 추론을 켠다.
- **통과 기준은 요약기와 같다.** `finish_reason`이 `stop`이어야 하고, 응답이 JSON으로 읽혀야 하고, `check_summarized`를 통과해야 한다. 모델 서버의 `/tokenize` 길이 검사는 하지 않는다. 긴 기사는 모델의 컨텍스트 길이를 따로 확인한다(예: `microsoft/phi-4`는 16,384토큰).
- OpenRouter 공급자는 양자화한 모델을 쓸 수 있어서, 직접 띄운 모델 서버와 품질이 다를 수 있다.

## 프롬프트를 바꿀 때 전후 비교

같은 기사 묶음을 바꾸기 전 코드와 바꾼 뒤 코드로 한 번씩 요약하고 `score_results.py`로 비교한다. 바꾸기 전 코드는 `git worktree add --detach <경로> <커밋>`으로 따로 꺼내 그 안의 `compare_models.py`를 쓴다.

```sh
uv run python model-eval/compare_models.py --articles /tmp/eval/articles --out /tmp/eval/v2 \
    --base-url http://localhost:8000 --models gemma-4-26b-a4b-it-qat-q4_0 --workers 1
uv run python model-eval/score_results.py --articles /tmp/eval/articles --results /tmp/eval/v2 --gold /tmp/eval/gold.json
```

- `--gold`는 `[{"n": 1, "category": "hardware"}, ...]` 형식의 JSON이다. `n`은 기사 파일 번호다. 없으면 카테고리 정답률을 건너뛴다.
- `rule_suspect_points`는 현재 요약기의 규칙 검사에서 의심 표현이 나온 줄 수다. `--details <경로>`로 저장한 결과에서 `rule_context_terms`는 원문 일치 여부와 관계없이 근거 대조가 필요한 표현, `rule_unseen`은 제목과 본문에서 못 찾은 표현을 줄별로 보여 준다. `points_with_unseen_terms`는 v2 측정 당시 본문에서 글자만 비교한 값이다.
- 기사는 큐에서 받지 않아도 된다. 크롤러를 로컬에서 실행해 JSON Lines로 받은 뒤(`crawler/RUN_GUIDE.md`) 한 줄씩 `<n>.json`으로 나눠 저장하면 된다. 이 방법은 큐를 건드리지 않는다.
- 처리 시간은 모델 서버 설정(`--n-cpu-moe` 등)에 따라 달라지므로, 비교하는 두 실행은 같은 설정에서 돌린다.
- 스키마 v2 측정(#52)에 쓴 기사 30건은 [`sets/2026-12-01-30.json`](sets/2026-12-01-30.json)에 있다. 기사 번호(`n`), 카테고리 정답, `article_id`, URL, 제목만 두고 본문은 넣지 않았다. `--gold`로 그대로 넘길 수 있다. 본문이 필요하면 URL로 다시 받는다. 원문이 바뀌었을 수 있으므로 `char_count`로 확인한다.

