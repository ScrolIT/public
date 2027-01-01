# 요약 모델 서버 컨테이너 트러블슈팅

지금 이미지는 llama.cpp(`llama-server`)로 gemma-4-26B를 띄운다. 아래 "이전 vLLM 이미지에서 겪은 문제"는 vLLM으로 Qwen3.5-2B를 띄우던 때의 기록이다.

## 시작할 때 cudaMalloc out of memory

- 증상: `nvidia-smi`로는 VRAM이 거의 비어 있는데(9MiB / 8192MiB) 시작하자마자 아래 로그로 종료된다

  ```
  ggml_backend_cuda_buffer_type_alloc_buffer: allocating 6875.27 MiB on device 0: cudaMalloc failed: out of memory
  llama_init_from_model: failed to initialize the context: failed to allocate compute pp buffers
  ```

- 원인: 모델 가중치가 아니라 프롬프트 처리용 계산 버퍼(compute buffer)가 6.9GB를 요구했다
  - llama.cpp는 한 번에 토큰 32개 이상을 처리할 때, RAM에 둔 가중치를 GPU로 복사해 GPU에서 계산한다(op offload, 기본으로 켜짐)
  - `--cpu-moe`로 전문가 가중치를 모두 RAM에 두면, 이 복사본을 둘 자리를 시작할 때 VRAM에 미리 잡는다. 이 자리가 6.9GB였다
  - `-ub 128`로 배치를 줄여도 9.27GB로 거의 그대로였다. 계산 중간값이 아니라 가중치 복사본 자리가 대부분이다
  - `nvidia-smi`의 8,192MiB를 다 쓸 수는 없다. llama.cpp가 본 빈 공간은 7,671MiB였다
- 해결: `--no-op-offload`. 계산 버퍼가 252MiB로 줄고 전체 VRAM 사용이 약 2.8GB가 된다(Inkling-2-Mini 기준, gemma도 비슷하다)
- 대가: 프롬프트 읽기의 전문가 계산도 CPU가 한다. 긴 기사일수록 읽는 시간이 길어진다
- 나중에 `--cpu-moe`를 `--n-cpu-moe 19`로 바꿔 11개 층의 전문가를 GPU에 올렸다(VRAM 약 7.3GB). `--no-op-offload`는 그대로 둔다. GPU에 올린 층은 복사본이 필요 없지만, RAM에 남은 19개 층의 복사본 자리는 여전히 필요하기 때문이다(RUN_GUIDE.md "`--n-cpu-moe` 값 고르기", 2026-12-01)
- 2026-12-04에 기본 모델을 `Q6_K`(21.29GiB)로 바꾸면서 `--n-cpu-moe 24`(GPU 전문가 6개 층, VRAM 7,373MiB)로 조정했다. `--no-op-offload`는 그대로 둔다.
- 함께 알아 둘 것: `--n-gpu-layers 99`처럼 층 수를 직접 주면 llama.cpp가 메모리에 맞게 설정을 줄이는 자동 맞춤이 꺼진다. 로그에 `n_gpu_layers already set by user to 99, abort`가 나온다
- 원인을 찾은 방법: `-lv 4`로 띄우면 `CUDA0 model buffer`, `KV buffer`, `compute buffer size`가 각각 찍힌다

## llama.cpp 릴리스 빌드 고르기

- 호스트 드라이버(595.91)가 CUDA 13.2까지 지원해서, 릴리스의 CUDA 13.5 빌드는 쓸 수 없다. CUDA 12.8 빌드를 쓴다
- 릴리스는 실행 파일 묶음(`llama-<빌드>-bin-ubuntu-cuda-12.8-x64.tar.gz`)과 CUDA 런타임 묶음(`cudart-llama-<빌드>-bin-ubuntu-cuda-12.8-x64.tar.gz`)으로 나뉜다
  - 호스트에서는 실행 파일 묶음만으로 돌았다. 호스트의 `/usr/lib/x86_64-linux-gnu`에 `libcudart.so.12`, `libcublas.so.12`가 이미 있었기 때문이다
  - 컨테이너에는 그 라이브러리가 없으므로 런타임 묶음도 넣고 `LD_LIBRARY_PATH`로 찾게 한다
- `libcuda.so.1`(드라이버)은 이미지에 넣지 않는다. `--gpus all`로 띄우면 NVIDIA Container Toolkit이 호스트 것을 넣어 준다
- 실행 파일이 쓰는 시스템 라이브러리는 `ldd llama-server`로 확인했다. `ubuntu:26.04` 이미지에 없는 것은 `libgomp1`뿐이었다
- llama.cpp 공식 Docker 이미지(`ghcr.io/ggml-org/llama.cpp:server-cuda`)도 있지만, 빌드 번호로 고정된 태그(`server-cuda-b12887`)를 찾지 못해 쓰지 않았다

## start.sh 첫 줄의 shebang

- 증상: 컨테이너 실행 시 `exec format error`
- 원인: `start.sh` 1행에 shebang(`#!/bin/sh`)이 없었음
- `CMD ["./start.sh"]` 같은 exec form은 셸을 거치지 않고 커널(`execve`)이 파일을 바로 실행한다
- 커널은 파일 앞부분이 ELF 바이너리도 아니고 `#!`도 아니면 `ENOEXEC`를 반환하고, Docker는 이를 `exec format error`로 보여준다
- 터미널에서 `./start.sh`가 되는 건 bash가 `ENOEXEC`를 받으면 스크립트로 다시 읽어 주기 때문. 컨테이너에는 그렇게 해 줄 셸이 없다

## start.sh에서 exec를 쓰는 이유

- `exec`는 새 프로세스를 만들지 않고 현재 셸(PID 1)을 서버 프로세스(지금은 llama-server, 이전에는 vllm)로 바꿔 끼운다
- Docker는 `docker stop` 시 PID 1에 SIGTERM을 보내고 10초 대기, 그래도 프로세스가 남아 있으면 SIGKILL로 강제 종료
- exec 없음: PID 1 = sh, 서버는 그 자식
  - SIGTERM을 sh가 받지만 서버에 전달하지 않음
  - PID 1은 핸들러를 등록하지 않은 신호를 무시하므로 sh도 안 죽음 -> 10초 후 SIGKILL로 강제 종료
- exec 있음: PID 1 = 서버
  - SIGTERM을 서버가 직접 받아 정상 종료 (GPU 메모리 정리, 처리 중 요청 마무리)
  - 컨테이너 종료 코드도 서버의 것이 됨
- 실행 자체는 exec 없어도 된다
- `LLM_LOG_DIR`을 주면(compose) exec를 쓰지 않고 셸이 PID 1로 남는다
  - PID 1이 끝나면 컨테이너의 다른 프로세스도 바로 종료된다. 서버가 PID 1이면 충돌 직전의 로그를 파일에 다 쓰기 전에 끊길 수 있다
  - 대신 `start.sh`가 SIGTERM을 서버에 전달하고, 로그를 다 쓴 뒤 서버의 종료 코드로 끝난다

## 컨테이너가 띄우자마자 종료됨

- 컨테이너 안 메인 프로세스가 끝나면 바로 컨테이너는 종료됨
- 예를 들어 `printf` 후 `return 0` 하는 c 프로그램을 기본 명령으로 지정해놓으면 바로 종료됨
- bash를 기본 명령으로 지정해놓으면?
  - bash는 원래 stdin을 읽으며 대기하는 프로세스임
  - -d만 쓰면 bash의 stdin이 /dev/null, 실행하던거 끝나면 셸이 바로 EOF를 받고 종료됨
  - -it를 같이 쓰면 셸이 터미널에 연결되어 입력을 기다리며 대기
- 해결: 무한루프를 돌게 하거나 -dit를 붙이면 됨
- 지금 이미지는 모델 파일이 없을 때도 바로 종료한다. `docker logs`에 `model file not found: ...`가 나오면 `/models` 마운트를 확인한다

## 이전 vLLM 이미지에서 겪은 문제

### pip에 `--torch-backend=auto`를 붙이면 에러
- `--torch-backend=auto`는 uv 전용 옵션이라 pip는 인식하지 못한다
- 그래서 이미지에 uv를 설치하고 `uv pip install`로 vllm을 설치했다

### `uv pip install --system`에서 externally-managed-environment 에러
- apt로 설치한 Ubuntu의 Python은 externally managed(PEP 668)로 표시되어 있어서, 시스템 site-packages에 설치하는 것을 거부한다
- `uv pip install --system`은 `python:3.x` 같은 공식 Python 이미지에서나 통하는 방식
- 해결: `--system`을 빼고 venv(`/opt/venv`)를 만들어 거기에 설치, `PATH`에 venv를 앞에 둔다

### CUDA toolkit을 설치한 이유
- vLLM wheel이 torch와 CUDA 런타임 라이브러리(`libcudart` 등)를 pip 패키지로 함께 설치하지만, 실행 중에 컴파일하는 커널이 있어서 toolkit이 필요하다
- toolkit 없이 띄우면 모델 로딩(약 4GiB)까지 끝난 뒤 `RuntimeError: Engine core initialization failed`로 종료된다. 근본 원인은 로그에서 그 위에 나온다
  - `Failed to find C compiler`: Qwen3.5는 일부 층이 linear attention(GDN)이라 Triton 커널을 쓴다. Triton은 처음 실행할 때 커널을 부르는 작은 C 런처를 컴파일하는데, C 컴파일러가 없었다
  - `Could not find nvcc and default cuda_home='/usr/local/cuda' doesn't exist`: vLLM은 top-k/top-p 샘플링에 FlashInfer 커널을 쓰고, FlashInfer는 이 커널을 처음 쓸 때 nvcc로 JIT 컴파일한다
- `cuda-toolkit-13-4`를 설치한 이미지로는 정상 실행되는 것을 확인했다
- toolkit 없이 띄우는 방법도 확인했다. 이미지가 수 GB 작아진다
  - `gcc`, `libc6-dev`를 설치한다. Python 헤더(`Python.h`)는 uv가 받은 Python에 이미 들어 있다
  - `VLLM_USE_FLASHINFER_SAMPLER=0`으로 FlashInfer 샘플러를 끄고 PyTorch 구현을 쓴다
  - 샘플러를 끌지는 정하지 않은 채 llama.cpp로 바꿨다

### `--max_num_seqs 86`을 넣은 이유
- 빼고 띄우면 시작하다가 컨테이너가 죽었다
- Qwen3.5-2B는 하이브리드 구조라 요청마다 선형 attention 상태 블록을 KV 캐시에 따로 잡는다. RTX 3070에서 KV 캐시에 쓸 수 있는 메모리가 0.85GiB뿐이라, 기본값(보통 256)으로는 블록이나 CUDA graph 캡처 메모리가 모자랐던 것으로 보인다
