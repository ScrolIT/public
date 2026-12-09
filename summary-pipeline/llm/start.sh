#!/bin/sh
# 요약 모델 서버를 띄운다. 옵션의 이유는 RUN_GUIDE.md "start.sh 옵션"에 있다.
# exec 사용: TROUBLESHOOTING.md "start.sh에서 exec를 쓰는 이유"
#
# 모델 파일은 이미지에 없다. 호스트 디렉터리를 /models로 마운트하고,
# 다른 파일을 쓰려면 MODEL_PATH를 바꾼다.
MODEL_PATH="${MODEL_PATH:-/models/google_gemma-4-26B-A4B-it-Q6_K.gguf}"
MODEL_ALIAS="${MODEL_ALIAS:-gemma-4-26b-a4b-it-q6_k}"
LLAMA_THREADS="${LLAMA_THREADS:-6}"
# Layers, from the first, whose expert weights stay in RAM. The model has 30;
# with Q6_K (21.29 GiB), keeping 24 layers in RAM leaves 6 layers' experts +
# attention + KV cache on GPU (~7,373 MiB VRAM, ~470 MiB spare on RTX 3070 8GB).
# 30 keeps all experts in RAM.
LLAMA_N_CPU_MOE="${LLAMA_N_CPU_MOE:-24}"

if [ ! -f "$MODEL_PATH" ]; then
    echo "model file not found: $MODEL_PATH (mount the model directory at /models, see RUN_GUIDE.md)" >&2
    exit 1
fi

exec llama-server \
    --model "$MODEL_PATH" \
    --alias "$MODEL_ALIAS" \
    --host 0.0.0.0 --port 8000 \
    --jinja \
    --n-gpu-layers 99 --n-cpu-moe "$LLAMA_N_CPU_MOE" --no-op-offload \
    --ctx-size 32768 --parallel 1 \
    --threads "$LLAMA_THREADS"
