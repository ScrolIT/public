#!/bin/sh
# 요약 모델 서버를 띄운다. 옵션의 이유는 RUN_GUIDE.md "start.sh 옵션"에 있다.
# exec 사용: TROUBLESHOOTING.md "start.sh에서 exec를 쓰는 이유"
# LLM_LOG_DIR을 주면 로그를 파일로도 남긴다: RUN_GUIDE.md "로그 수집"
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

# With LLM_LOG_DIR set, everything printed from here on also goes to log files
# through log-writer.sh, including messages from this script.
if [ -n "$LLM_LOG_DIR" ]; then
    log_pipe=$(mktemp -u)
    mkfifo "$log_pipe"
    "$(dirname "$0")/log-writer.sh" < "$log_pipe" &
    writer=$!
    exec > "$log_pipe" 2>&1
    rm "$log_pipe"
fi

# Exit after the log writer has written what it still holds. The container's
# other processes are killed when PID 1 exits, and the last lines before a
# crash are the ones that matter.
finish() {
    if [ -n "$LLM_LOG_DIR" ]; then
        exec > /dev/null 2>&1
        wait "$writer"
    fi
    exit "$1"
}

if [ ! -f "$MODEL_PATH" ]; then
    echo "model file not found: $MODEL_PATH (mount the model directory at /models, see RUN_GUIDE.md)" >&2
    finish 1
fi

# Verbosity 3 is info. Requests, including the poller's /health checks, are
# only logged above it.
set -- llama-server \
    --model "$MODEL_PATH" \
    --alias "$MODEL_ALIAS" \
    --host 0.0.0.0 --port 8000 \
    --jinja \
    --n-gpu-layers 99 --n-cpu-moe "$LLAMA_N_CPU_MOE" --no-op-offload \
    --ctx-size 32768 --parallel 1 \
    --threads "$LLAMA_THREADS" \
    --log-verbosity 3

if [ -z "$LLM_LOG_DIR" ]; then
    exec "$@"
fi

# This shell stays PID 1 to wait for the log writer, so it passes the stop
# signal on to the server itself.
"$@" &
server=$!
trap 'kill -TERM "$server" 2>/dev/null' TERM INT
status=0
# A trapped signal ends wait early, with the server still shutting down.
while kill -0 "$server" 2>/dev/null; do
    wait "$server"
    status=$?
done
if [ "$status" -ne 0 ]; then
    echo "llama-server exited with status $status" >&2
fi
finish "$status"
