#!/usr/bin/env bash
# Move articles from the news DLQ back to the news queue, a few at a time
# (--batch, default 3), and only while the poller has nothing else to do, so
# new articles wait behind at most one batch of old ones.
#
#   ./redrive-dlq.sh -n                 # dry run: check 10 messages, move nothing
#   ./redrive-dlq.sh -n --max 50        # dry run over 50 messages
#   ./redrive-dlq.sh                    # move until 21:00 KST or the DLQ runs dry
#   ./redrive-dlq.sh --max 5            # move at most 5 articles
#
# Which messages move: those the poller itself would accept. Each body is
# checked with parse_crawled() inside the scrolit-poller image, so the check is
# the poller's own (schema_version 1 plus common/news-crawled-message.schema.json).
# Articles the crawler cut at 80000 characters (content.truncated) are skipped:
# the crawler sends those to the DLQ on purpose. Anything else in the DLQ, such
# as messages from the summarized queue, fails the schema and is skipped.
#
# Pacing: up to --batch messages move only while the news queue holds at most
# --max-busy messages (visible + in flight + delayed, default 0), then the
# script waits for the poller to finish them. Outside --hours (KST, default
# 9-21) it stops.
#
# Safety:
#   - Send first, record in moved.tsv, then delete. A failed send leaves the
#     message in the DLQ; a failed delete stops the run, and a later run
#     deletes the leftover DLQ copy without sending it again.
#   - Skipped messages are hidden in the DLQ for 11 hours and listed in
#     skipped.tsv, so they are not checked again and again.
#   - If --max-returned moved articles come back to the DLQ in one run (the
#     poller is failing again, e.g. an expired API key), the script writes a
#     "halted" file and every later run refuses to start until it is removed.
#
# State lives in $STATE_DIR (default ~/.local/state/scrolit-redrive-dlq):
# moved.tsv, skipped.tsv, halted, lock. One run at a time (flock), so cron can
# start it often:
#
#   */10 0-11 * * * /path/to/summary-pipeline/poller/scripts/redrive-dlq.sh >> ~/.local/state/scrolit-redrive-dlq/run.log 2>&1
#
# cron reads the hours in the server's time zone; 0-11 is 09:00-20:50 KST on a
# UTC server. The script checks --hours in KST itself either way.
#
# Credentials come from the usual AWS CLI chain. The poller and operator users
# cannot read the DLQ, so use an admin profile. Needs aws (v2), jq, flock and
# docker with the scrolit-poller image.
set -euo pipefail

export PATH="/usr/local/bin:$PATH"
export AWS_REGION="${AWS_REGION:-ap-northeast-2}"
# Bodies are UTF-8 JSON; read file:// parameters as UTF-8 whatever the locale.
export AWS_CLI_FILE_ENCODING=UTF-8

QUEUE_NAME="${NEWS_QUEUE_NAME:-scrolit-dev-news-crawled}"
DLQ_NAME="${NEWS_DLQ_NAME:-${QUEUE_NAME}-dlq}"
POLLER_IMAGE="${POLLER_IMAGE:-scrolit-poller:latest}"
STATE_DIR="${STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/scrolit-redrive-dlq}"

DRY_RUN=0
MAX_MOVES=0          # 0: no limit (dry run: 10)
BATCH=3              # articles moved each time the news queue is empty
START_HOUR=9
END_HOUR=21
MAX_BUSY=0
MAX_RETURNED=3
ANY_TIME=0

POLL_SECONDS=60      # wait between queue checks while the poller is busy
SETTLE_SECONDS=90    # wait after a move; queue counts lag by about a minute
HOLD_SECONDS=300     # a received DLQ message stays hidden this long
# SQS caps a message's total visibility at 12 hours from its receive, so a
# skipped message is hidden for 11 hours, not 12.
SKIP_HIDE_SECONDS=39600
DRY_HOLD_SECONDS=900
EMPTY_RECEIVES_TO_STOP=2

usage() {
  cat >&2 <<EOF
usage: $0 [-n] [--max N] [--batch N] [--hours START-END] [--max-busy N] [--max-returned N] [--any-time]
  -n, --dry-run       check messages and print the verdicts; move nothing
  --max N             move (dry run: check) at most N messages
  --batch N           move up to N articles each time the news queue is empty (default ${BATCH})
  --hours START-END   KST hours to run in, end exclusive (default ${START_HOUR}-${END_HOUR})
  --max-busy N        move only while the news queue holds at most N messages (default ${MAX_BUSY})
  --max-returned N    halt after N moved articles come back in one run (default ${MAX_RETURNED})
  --any-time          ignore --hours
EOF
  exit 2
}

log() { printf '%s %s\n' "$(date '+%F %T%z')" "$*"; }
die() { log "error: $*" >&2; exit 1; }

while (($#)); do
  case "$1" in
    -n | --dry-run) DRY_RUN=1 ;;
    --max) MAX_MOVES="${2:?}"; shift ;;
    --batch) BATCH="${2:?}"; shift ;;
    --hours)
      [[ "${2:-}" =~ ^([0-9]{1,2})-([0-9]{1,2})$ ]] || usage
      START_HOUR=$((10#${BASH_REMATCH[1]})); END_HOUR=$((10#${BASH_REMATCH[2]})); shift ;;
    --max-busy) MAX_BUSY="${2:?}"; shift ;;
    --max-returned) MAX_RETURNED="${2:?}"; shift ;;
    --any-time) ANY_TIME=1 ;;
    -h | --help) usage ;;
    *) usage ;;
  esac
  shift
done
[[ "$MAX_MOVES" =~ ^[0-9]+$ && "$BATCH" =~ ^[1-9][0-9]*$ && "$MAX_BUSY" =~ ^[0-9]+$ && "$MAX_RETURNED" =~ ^[1-9][0-9]*$ ]] || usage
((START_HOUR < END_HOUR && END_HOUR <= 24)) || usage
((DRY_RUN && MAX_MOVES == 0)) && MAX_MOVES=10

for tool in aws jq flock docker; do
  command -v "$tool" >/dev/null || die "$tool not found"
done
docker image inspect "$POLLER_IMAGE" >/dev/null 2>&1 || die "image $POLLER_IMAGE not found"

mkdir -p "$STATE_DIR"
MOVED_LOG="$STATE_DIR/moved.tsv"      # time, dlq message id, new message id, article id
SKIPPED_LOG="$STATE_DIR/skipped.tsv"  # time, dlq message id, reason
HALT_FILE="$STATE_DIR/halted"
touch "$MOVED_LOG" "$SKIPPED_LOG"

exec 9>"$STATE_DIR/lock"
if ! flock -n 9; then
  log "another run holds $STATE_DIR/lock; exiting"
  exit 0
fi
if ((!DRY_RUN)) && [[ -e "$HALT_FILE" ]]; then
  die "halted earlier: $(cat "$HALT_FILE"). Fix the poller, then remove $HALT_FILE"
fi

WORK="$(mktemp -d)"
DRY_RECEIPTS=()
cleanup() {
  # A dry run gives back what it held, so the DLQ looks untouched.
  local receipt
  for receipt in "${DRY_RECEIPTS[@]}"; do
    aws sqs change-message-visibility --queue-url "$DLQ_URL" \
      --receipt-handle "$receipt" --visibility-timeout 0 >/dev/null 2>&1 ||
      log "could not release a message; visible again within ${DRY_HOLD_SECONDS}s"
  done
  rm -rf "$WORK"
}
trap cleanup EXIT

QUEUE_URL="$(aws sqs get-queue-url --queue-name "$QUEUE_NAME" --query QueueUrl --output text)"
DLQ_URL="$(aws sqs get-queue-url --queue-name "$DLQ_NAME" --query QueueUrl --output text)"

# The poller's own check. Prints "ok<TAB>article_id" or "skip<TAB>reason".
read -r -d '' VALIDATE_PY <<'EOF' || true
import sys
from poller.message import InvalidMessage, parse_crawled

def clean(text):
    return " ".join(str(text).split())[:200]

try:
    message = parse_crawled(sys.stdin.read())
except InvalidMessage as e:
    print("skip\tschema: " + clean(e))
    sys.exit(0)
if message["content"].get("truncated"):
    print("skip\ttruncated by the crawler")
    sys.exit(0)
print("ok\t" + message["article_id"])
EOF

validate() {
  docker run --rm -i --network none --entrypoint python "$POLLER_IMAGE" -c "$VALIDATE_PY" <"$WORK/body"
}

in_window() {
  ((ANY_TIME)) && return 0
  local hour
  hour=$((10#$(TZ=Asia/Seoul date +%H)))
  ((hour >= START_HOUR && hour < END_HOUR))
}

queue_depth() {
  aws sqs get-queue-attributes --queue-url "$QUEUE_URL" \
    --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible ApproximateNumberOfMessagesDelayed \
    --query Attributes --output json | jq '[.[] | tonumber] | add'
}

hide() {  # receipt seconds
  # Not fatal: a message left visible only comes back after HOLD_SECONDS and is
  # recognised from skipped.tsv without running the validator again.
  aws sqs change-message-visibility --queue-url "$DLQ_URL" \
    --receipt-handle "$1" --visibility-timeout "$2" >/dev/null ||
    log "could not hide $MSG_ID; it is visible again within ${HOLD_SECONDS}s"
}

# Receives one DLQ message into $WORK/msg.json and $WORK/body.
# Returns 0 with a message, 1 when none came, 2 when the call failed.
receive_one() {
  local hold="$1"
  aws sqs receive-message --queue-url "$DLQ_URL" \
    --max-number-of-messages 1 --wait-time-seconds 10 --visibility-timeout "$hold" \
    --message-attribute-names All --output json >"$WORK/recv.json" || return 2
  [[ -s "$WORK/recv.json" ]] || return 1
  jq -e '.Messages[0]' "$WORK/recv.json" >"$WORK/msg.json" 2>/dev/null || return 1
  jq -j '.Body' "$WORK/msg.json" >"$WORK/body"
  MSG_ID="$(jq -r '.MessageId' "$WORK/msg.json")"
  RECEIPT="$(jq -r '.ReceiptHandle' "$WORK/msg.json")"
}

# Sends $WORK/body (with its message attributes, if any) to the news queue.
send_to_queue() {
  local args=(--queue-url "$QUEUE_URL" --message-body "file://$WORK/body" --query MessageId --output text)
  jq '(.MessageAttributes // {}) | map_values(
        {DataType} + (if .StringValue then {StringValue} else {} end)
                   + (if .BinaryValue then {BinaryValue} else {} end))' \
    "$WORK/msg.json" >"$WORK/attrs.json"
  if [[ "$(jq 'length' "$WORK/attrs.json")" != 0 ]]; then
    args+=(--message-attributes "file://$WORK/attrs.json")
  fi
  aws sqs send-message "${args[@]}"
}

moved=0 skipped=0 returned=0 empty=0
declare -A verdicts=()

if ((DRY_RUN)); then
  log "dry run: checking up to $MAX_MOVES messages in $DLQ_NAME; nothing is moved"
  checked=0
  while ((checked < MAX_MOVES && empty < EMPTY_RECEIVES_TO_STOP)); do
    rc=0; receive_one "$DRY_HOLD_SECONDS" || rc=$?
    ((rc == 2)) && die "receive from $DLQ_NAME failed"
    if ((rc == 1)); then
      empty=$((empty + 1)); continue
    fi
    empty=0
    DRY_RECEIPTS+=("$RECEIPT")
    checked=$((checked + 1))
    IFS=$'\t' read -r verdict detail < <(validate) || die "validator failed on $MSG_ID"
    if [[ "$verdict" == ok ]] && cut -f2 "$MOVED_LOG" | grep -qxF "$MSG_ID"; then
      verdict=skip detail="already sent; delete failed earlier"
    elif [[ "$verdict" == ok ]] && cut -f3 "$MOVED_LOG" | grep -qxF "$MSG_ID"; then
      verdict=skip detail="came back after an earlier move"
    fi
    log "$verdict $MSG_ID $detail"
    key="$verdict"; [[ "$verdict" == skip ]] && key="skip: ${detail%%:*}"
    verdicts[$key]=$((${verdicts[$key]:-0} + 1))
  done
  for key in "${!verdicts[@]}"; do log "summary: $key = ${verdicts[$key]}"; done
  log "dry run done: checked $checked; releasing them"
  exit 0
fi

halt() {
  printf '%s %s\n' "$(date '+%F %T%z')" "$*" >"$HALT_FILE"
  die "$* (wrote $HALT_FILE)"
}

log "moving schema-valid articles from $DLQ_NAME to $QUEUE_NAME (hours ${START_HOUR}-${END_HOUR} KST, batch $BATCH, max busy $MAX_BUSY)"
dlq_dry=0
while ((!dlq_dry)); do
  if ((MAX_MOVES > 0 && moved >= MAX_MOVES)); then
    log "reached --max $MAX_MOVES"; break
  fi
  if ! in_window; then
    log "outside ${START_HOUR}-${END_HOUR} KST"; break
  fi
  depth="$(queue_depth)"
  if ((depth > MAX_BUSY)); then
    sleep "$POLL_SECONDS"; continue
  fi

  # The news queue is empty: move up to BATCH articles, then let the poller work.
  batch_moved=0
  while ((batch_moved < BATCH)) && ! ((MAX_MOVES > 0 && moved >= MAX_MOVES)); do
    rc=0; receive_one "$HOLD_SECONDS" || rc=$?
    ((rc == 2)) && die "receive from $DLQ_NAME failed"
    if ((rc == 1)); then
      empty=$((empty + 1))
      if ((empty >= EMPTY_RECEIVES_TO_STOP)); then
        log "no visible message left in $DLQ_NAME (skipped ones stay hidden for up to 11 h)"
        dlq_dry=1; break
      fi
      continue
    fi
    empty=0

    if cut -f2 "$SKIPPED_LOG" | grep -qxF "$MSG_ID"; then
      hide "$RECEIPT" "$SKIP_HIDE_SECONDS"; continue
    fi
    if cut -f2 "$MOVED_LOG" | grep -qxF "$MSG_ID"; then
      if ! aws sqs delete-message --queue-url "$DLQ_URL" --receipt-handle "$RECEIPT"; then
        die "delete failed again for already-sent $MSG_ID"
      fi
      log "deleted leftover DLQ message $MSG_ID (already sent in an earlier run)"
      continue
    fi
    if cut -f3 "$MOVED_LOG" | grep -qxF "$MSG_ID"; then
      returned=$((returned + 1))
      printf '%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$MSG_ID" "came back after an earlier move" >>"$SKIPPED_LOG"
      hide "$RECEIPT" "$SKIP_HIDE_SECONDS"
      log "returned $MSG_ID: a moved article failed again ($returned this run)"
      ((returned >= MAX_RETURNED)) && halt "$returned moved articles came back to the DLQ; is the poller failing?"
      continue
    fi

    IFS=$'\t' read -r verdict detail < <(validate) || die "validator failed on $MSG_ID; it is visible again in ${HOLD_SECONDS}s"
    if [[ "$verdict" != ok ]]; then
      skipped=$((skipped + 1))
      printf '%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$MSG_ID" "$detail" >>"$SKIPPED_LOG"
      hide "$RECEIPT" "$SKIP_HIDE_SECONDS"
      log "skip $MSG_ID $detail"
      continue
    fi
    article_id="$detail"

    if ! new_id="$(send_to_queue)"; then
      die "send failed for $MSG_ID; it stays in the DLQ"
    fi
    printf '%s\t%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$MSG_ID" "$new_id" "$article_id" >>"$MOVED_LOG"
    if ! aws sqs delete-message --queue-url "$DLQ_URL" --receipt-handle "$RECEIPT"; then
      die "delete failed for $MSG_ID after it was sent as $new_id: the article is in both queues"
    fi
    moved=$((moved + 1)) batch_moved=$((batch_moved + 1))
    log "moved $article_id ($MSG_ID -> $new_id), $moved this run"
  done
  ((batch_moved > 0)) && sleep "$SETTLE_SECONDS"
done
log "done: moved $moved, skipped $skipped, returned $returned"
