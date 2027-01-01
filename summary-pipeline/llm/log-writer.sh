#!/bin/bash
# Copies stdin to stdout and to <LLM_LOG_DIR>/llama-server-<UTC time>.log, each
# line prefixed with the UTC time: llama-server only prints the time since it
# started. start.sh pipes the server's output through this.
#
# Files are never renamed. Fluent Bit keeps its read position per inode and
# path, so a renamed file may look new and be sent again.
# poller/poller/logs.py follows the same scheme.
export LC_ALL=C TZ=UTC

dir="$LLM_LOG_DIR"
max_bytes="${LLM_LOG_MAX_BYTES:-10485760}"
max_files="${LLM_LOG_MAX_FILES:-5}"

mkdir -p "$dir"
shopt -s nullglob

file=""
size=0
# Go on with the newest file after a restart, so restarts alone do not push
# older files out.
files=("$dir"/llama-server-*.log)
if [ "${#files[@]}" -gt 0 ]; then
    file="${files[-1]}"
    size=$(stat -c %s "$file")
fi

while IFS= read -r line || [ -n "$line" ]; do
    printf -v now '%(%Y-%m-%dT%H:%M:%S)T' -1
    line="${now}Z $line"
    printf '%s\n' "$line"
    length=$((${#line} + 1))
    if [ -z "$file" ] || { [ "$size" -gt 0 ] && [ $((size + length)) -gt "$max_bytes" ]; }; then
        printf -v now '%(%Y%m%dT%H%M%S)T' -1
        file="$dir/llama-server-$now.${EPOCHREALTIME#*.}Z.log"
        size=0
        : >> "$file"
        files=("$dir"/llama-server-*.log)
        for ((i = 0; i < ${#files[@]} - max_files; i++)); do
            rm -f "${files[i]}"
        done
    fi
    # A failed write (a full disk) is reported and skipped: the server must go on.
    printf '%s\n' "$line" >> "$file" && size=$((size + length))
done
