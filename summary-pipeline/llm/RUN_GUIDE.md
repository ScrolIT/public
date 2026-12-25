# 요약 모델 서버 실행 가이드

요약기(poller)가 부르는 요약 모델 서버다. llama.cpp의 `llama-server`로 `google/gemma-4-26B-A4B-it` (`bartowski/google_gemma-4-26B-A4B-it-GGUF` `Q6_K` GGUF)를 띄우고, OpenAI 호환 API를 포트 8000으로 연다. 이전에는 vLLM으로 `Qwen/Qwen3.5-2B`를 띄웠다.

- 모델 파일은 이미지에 넣지 않는다. 호스트에 받아 두고 컨테이너의 `/models`로 읽기 전용 마운트한다.
- RTX 3070(8GB) 한 장 기준이다. 모델(21.29GiB)이 VRAM에 다 들어가지 않으므로, 30개 층 가운데 앞 24개 층의 전문가(MoE) 가중치는 RAM에 두고 CPU가 계산한다. 나머지 6개 층의 전문가와 모든 층의 attention, 라우터는 GPU가 계산한다.

## 1. 모델 파일 받기

호스트의 `/mnt/data/models` 아래에 받는다. 21.29GiB다.

```sh
mkdir -p /mnt/data/models/gemma-4-26B-A4B-it-Q6_K-gguf
uvx --from huggingface_hub hf download bartowski/google_gemma-4-26B-A4B-it-GGUF \
    google_gemma-4-26B-A4B-it-Q6_K.gguf \
    --local-dir /mnt/data/models/gemma-4-26B-A4B-it-Q6_K-gguf
```

이미지 입력은 쓰지 않으므로 `mmproj` 파일은 받지 않는다.

## 2. 이미지 빌드

`llm/`에서 실행한다. 이미지 안에는 llama.cpp 공식 릴리스 빌드(b12887, CUDA 12.8)만 들어 있고 약 2.2GB다. 빌드 번호와 체크섬은 `Dockerfile`의 `ARG`로 고정했다.

```sh
docker build -t scrolit-summary-ai:latest .
```

## 3. 실행

### docker run으로 모델 서버만

```sh
docker run -d --name scrolit-summary --gpus all -p 8000:8000 \
    -v /mnt/data/models/gemma-4-26B-A4B-it-Q6_K-gguf:/models:ro \
    scrolit-summary-ai:latest
```

- 다른 파일을 쓰려면 그 파일이 있는 디렉터리를 마운트하고 `-e MODEL_PATH=/models/<파일 이름>.gguf`를 준다.
- 모델 파일이 없으면 `model file not found: ...`를 출력하고 바로 종료한다.

### compose로 띄우기

`summary-pipeline/`에서 실행한다. compose 서비스 이름은 `llm`이고, 요약기는 `LLM_BASE_URL=http://llm:8000`으로 붙는다.

```sh
docker compose up -d llm      # 모델 서버만
docker compose up -d          # 모델 서버와 요약기 함께
```

- 요약기는 모델 서버의 `/health`가 응답하기 전까지 메시지를 받지 않는다. 모델을 불러오는 동안(수십 초)은 기다린다.
- 2026-12-01 전에는 서비스 이름이 `vllm`이었다. 예전 설정으로 만든 컨테이너가 남아 있으면 `docker compose up -d --remove-orphans`로 함께 정리한다.

모델 디렉터리를 바꾸려면 `MODEL_DIR`을 준다. 기본값은 `/mnt/data/models/gemma-4-26B-A4B-it-Q6_K-gguf`다.

```sh
MODEL_DIR=/mnt/data/models/다른-모델 docker compose up -d llm
```

## 4. 동작 확인

모델을 불러오는 데 수십 초가 걸린다. 그동안 `/health`는 503을 돌려준다.

```sh
curl -s localhost:8000/health            # {"status":"ok"}
curl -s localhost:8000/v1/models         # id가 gemma-4-26b-a4b-it-q6_k
curl -s localhost:8000/v1/chat/completions -H 'Content-Type: application/json' -d '{
  "messages":[{"role":"user","content":"다음 문장을 한 줄로 요약해: Fractile raised a $720 million Series C."}],
  "max_tokens":200, "temperature":0.2, "chat_template_kwargs":{"enable_thinking":false}}'
nvidia-smi                               # VRAM 약 7.4GB (7,373 MiB)
```

응답의 `timings`에 프롬프트 읽기 속도(`prompt_per_second`)와 생성 속도(`predicted_per_second`)가 나온다.

## start.sh 옵션

| 옵션 | 이유 |
| --- | --- |
| `--model`, `--alias` | 모델 파일 경로(`MODEL_PATH`)와 `/v1/models`에 보일 이름(`MODEL_ALIAS`). 요약기는 이 이름을 결과의 `summarization.model`에 적는다 |
| `--jinja` | 모델에 들어 있는 채팅 템플릿을 쓴다. gemma 템플릿은 `enable_thinking`의 기본값이 꺼짐이다. 요약기는 `enable_thinking: true`와 thinking 상한(`thinking_budget_tokens`)을 보내 추론을 켠다(2026-12-05부터). 서버의 `--reasoning-format`은 기본값(`auto`)이면 thinking을 `reasoning_content`로 분리해 준다 |
| `--n-gpu-layers 99` | 모든 층을 GPU에 둔다. 아래 `--n-cpu-moe`가 전문가 가중치 일부만 RAM으로 뺀다. 층의 attention과 KV 캐시는 모두 GPU에 남는다 |
| `--n-cpu-moe 24` | `Q6_K`(21.29GiB) 기준 앞 24개 층의 전문가 가중치를 RAM에 두고 CPU가 계산한다(`LLAMA_N_CPU_MOE`). 나머지 6개 층의 전문가와 attention·KV 캐시는 GPU에 둔다(VRAM 7,373 MiB / 여유 470 MiB). QAT Q4_0(13.45GiB)일 때는 `19`를 썼다(아래 "`--n-cpu-moe` 값 고르기") |
| `--no-op-offload` | 이 옵션이 없으면 시작할 때 VRAM이 부족해 실패한다(TROUBLESHOOTING.md "시작할 때 cudaMalloc out of memory") |
| `--ctx-size 32768`, `--parallel 1` | 컨텍스트 32,768토큰, 동시 처리 1건. 이전 vLLM 설정(`--max-model-len 32767`)과 같은 크기다 |
| `--log-verbosity 3` | 정보 수준까지만 남긴다. 기본값과 같지만, 요청 로그가 섞이지 않도록 명시했다(아래 "로그 수집") |
| `--threads 6` | 생성할 때 CPU 스레드 수(`LLAMA_THREADS`). Ryzen 5 7500F의 물리 코어 수에 맞췄다 |

## 로그 수집

`LLM_LOG_DIR`을 주면 로그를 표준 출력과 파일에 함께 쓴다. `compose.yml`은 `/var/log/scrolit/llm`(볼륨 `llm-logs`)을 주고, Fluent Bit가 이 파일을 `/scrolit/dev/llm` 로그 그룹으로 보낸다. Fluent Bit 구성과 확인 절차는 [`../poller/README.md`](../poller/README.md#cloudwatch로-보내기)에 있다. 변수를 주지 않는 `docker run`은 예전처럼 표준 출력에만 쓴다.

- `start.sh`가 `llama-server`의 출력을 `log-writer.sh`로 넘긴다. `llama-server`는 시작한 뒤 지난 시간만 찍으므로 줄마다 UTC 시각을 앞에 붙인다. `GGML_ASSERT`나 CUDA 오류처럼 로그 형식을 따르지 않는 줄과 `start.sh`의 메시지도 함께 남는다.
- `llama-server --log-file`은 쓰지 않는다. 로그 형식을 거치지 않은 오류와 `start.sh`의 메시지를 담지 못하고 크기에 따라 회전하지 않는다.
- 서버가 0이 아닌 코드로 끝나면 `llama-server exited with status N`을 남긴다. 컨테이너는 남은 로그를 다 쓴 뒤 끝난다.
- **정상 `/health` 요청은 기록되지 않는다.** 지금 빌드(b12887)는 로그 수준 3에서 요청을 남기지 않는다. 3일 동안 쓴 로그 15MB에도 `/health`가 한 줄도 없었다. 디버깅하려고 수준을 올려도 CloudWatch로는 가지 않도록 Fluent Bit가 `GET /health`의 200 응답을 거른다.

| 변수 | 기본값 | 내용 |
| --- | --- | --- |
| `LLM_LOG_DIR` | (없음, compose: `/var/log/scrolit/llm`) | 로그 파일을 쓸 디렉터리 |
| `LLM_LOG_MAX_BYTES` | `10485760` | 파일 하나의 최대 크기. 넘으면 새 파일을 연다 |
| `LLM_LOG_MAX_FILES` | `5` | 남겨 둘 파일 수. 하루 약 5MB를 쓰므로 열흘쯤 남는다 |

```sh
docker compose exec llm sh -c 'ls -l /var/log/scrolit/llm; tail -n 5 /var/log/scrolit/llm/*.log'
```

## 측정값

### `Q6_K` (`--n-cpu-moe 24`, 현재 기본값)

2026-12-04, RTX 3070 8GB, Ryzen 5 7500F, RAM 30GB에서 고정 기사 30건 4단계 검증 파이프라인으로 쟀다.

| 항목 | 값 |
| --- | --- |
| VRAM 사용 | 7,373 MiB (여유 470 MiB) |
| 프리필 / 생성 중앙값 | 247.9 / 31.6 토큰/초 |
| 1차 지연 / 재생성 지연 중앙값 | 21.30초 / 16.0초 |
| 4단계 검증 통과 (vs QAT Q4_0) | 1차 21/30 (70.0%, Q4_0 17/30), 3차 누적 30/30 (100%, 전원 strict) |

### 이전 QAT Q4_0 (`--n-cpu-moe 19`, 2026-12-01)

2026-12-01, RTX 3070 8GB, Ryzen 5 7500F, RAM 30GB에서 이 이미지로 쟀다.

| 항목 | 값 |
| --- | --- |
| VRAM 사용 | 약 7.3GB (전문가 외 가중치 1.5GB, GPU에 둔 전문가 4.4GB, KV 캐시 0.9GB 등) |
| RAM에 둔 전문가 가중치 | 약 7.6GB (19개 층) |
| 프롬프트 읽기 | 약 197 토큰/초 |
| 생성 | 약 50 토큰/초 |
| 기사 1건 (입력 7,549토큰, 출력 497토큰) | 48.3초 |
| 3만 토큰 입력 (입력 29,760토큰) | 163초 |

### `--n-cpu-moe` 값 고르기

2026-12-01에 같은 기사 3건(입력 1,468, 4,460, 7,549토큰)을 요약기 v2 프롬프트로 보내 쟀다. 30은 처음 설정(`--cpu-moe`)과 같다. GPU에 전문가 층을 하나 올릴 때마다 VRAM이 약 410MiB 늘고, 프롬프트 읽기와 생성이 모두 빨라진다.

| `--n-cpu-moe` | GPU에 둔 전문가 층 | VRAM | 프롬프트 읽기 | 생성 | 7,549토큰 기사 |
| --- | --- | --- | --- | --- | --- |
| 30 | 0 | 2.8GB | 132 토큰/초 | 38.8 토큰/초 | 66.8초 |
| 22 | 8 | 6.1GB | 171 토큰/초 | 46.6 토큰/초 | 53.3초 |
| 19 | 11 | 7.3GB | 197 토큰/초 | 50.1 토큰/초 | 48.3초 |
| 18 | 12 | 7.7GB | 207 토큰/초 | 52.1 토큰/초 | 44.8초 |

- 19를 쓴다. 18은 5%쯤 더 빠르지만 VRAM 여유가 0.5GB뿐이고, 처음 측정 때 llama.cpp가 본 빈 공간(7,671MiB)보다 많이 쓴다. 호스트의 다른 프로세스가 VRAM을 조금만 써도 시작할 때 메모리 부족으로 실패할 수 있다.
- 19와 18 모두 3만 토큰 입력(29,760토큰)을 끝까지 처리했고, 처리 중에도 VRAM이 늘지 않았다. KV 캐시와 계산 버퍼는 시작할 때 미리 잡기 때문이다.
- VRAM이 더 작은 GPU에서는 `LLAMA_N_CPU_MOE`를 키운다. 30이면 전문가를 모두 RAM에 둔다.
- 가중치를 두는 장치만 바뀌므로 요약 결과는 달라지지 않는다.

## 컨테이너 다루기

- 로그 보기: `docker logs -f scrolit-summary`. compose로 띄웠으면 `docker compose logs -f llm`이고, 컨테이너를 다시 만들기 전의 로그는 CloudWatch나 `llm-logs` 볼륨에서 본다
- 멈추기: `docker stop scrolit-summary`
- 내부 접속: `docker exec -it scrolit-summary /bin/bash`
- 컨테이너가 바로 종료될 때: TROUBLESHOOTING.md "컨테이너가 띄우자마자 종료됨"
