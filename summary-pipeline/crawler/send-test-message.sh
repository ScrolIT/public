#!/usr/bin/env bash
# Test stub for the crawler: wraps a local text file in a v1 news-crawled
# message (common/news-crawled-message.schema.json) and sends it to the news
# queue, so the poller and the model server can be tested without a real crawler.
#
#   ./send-test-message.sh samples/short-en.txt
#   ./send-test-message.sh samples/short-ko.txt "Custom title"
#   ./send-test-message.sh -n samples/short-en.txt   # print only, do not send
#
# The first line of the file is the title and the rest is the body. When a
# title is given as the second argument, the whole file is the body.
#
# Each run builds a fresh test URL, so article_id differs every time and a
# resent file is never dropped as a duplicate when results are stored. A body
# over 80000 characters is cut and sent to the dead-letter queue, as the real
# crawler does, which also fires the DLQ alarm.
#
# Credentials come from the usual AWS CLI chain (AWS_PROFILE, env vars, or
# the instance profile on the dev EC2). The dev operator and poller users
# cannot send, so run it locally with an admin profile or on the dev EC2.
set -euo pipefail

export AWS_REGION="${AWS_REGION:-ap-northeast-2}"
QUEUE_NAME="${NEWS_QUEUE_NAME:-scrolit-dev-news-crawled}"
DLQ_NAME="${NEWS_DLQ_NAME:-${QUEUE_NAME}-dlq}"
MAX_CHARS=80000

usage() {
  {
    echo "usage: $0 [-n] <text-file> [title]"
    echo "  -n  print the message to stdout without sending it"
  } >&2
  exit 2
}

die() {
  echo "error: $*" >&2
  exit 1
}

dry_run=false
if [ "${1:-}" = "-n" ]; then
  dry_run=true
  shift
fi
[ "$#" -ge 1 ] && [ "$#" -le 2 ] || usage

file=$1
[ -f "$file" ] || die "no such file: $file"

for cmd in jq sha256sum; do
  command -v "$cmd" >/dev/null || die "$cmd is required"
done
$dry_run || command -v aws >/dev/null || die "AWS CLI v2 is required"

now=$(date -u +%Y-%m-%dT%H:%M:%SZ)

# Already normalized: lowercase scheme and host, no fragment or query.
url="https://test.scroll-it.site/stub/$(date -u +%Y%m%dT%H%M%SZ)-$(od -An -N4 -tx4 /dev/urandom | tr -d ' ')"
article_id=$(printf '%s' "$url" | sha256sum | cut -d' ' -f1)

# jq counts and slices strings in code points, as the schema requires.
# The body is read with --rawfile, not -R: jq 1.8.1 reads -R input in chunks
# of about 8 KB and turns a multibyte character split across a chunk boundary
# into U+FFFD, which corrupts Korean text longer than that.
message=$(jq -n \
  --rawfile body "$file" \
  --arg article_id "$article_id" \
  --arg url "$url" \
  --arg title "${2:-}" \
  --arg now "$now" \
  --argjson max "$MAX_CHARS" '
  (if $title != "" then [$title, $body]
   else ($body | index("\n") // length) as $i | [$body[:$i], $body[$i:]]
   end) as [$title, $body]
  | ($body | sub("^\\s+"; "")) as $body
  | if $title == "" then error("the title is empty") else . end
  | ($body | length) as $original
  | if $original == 0 then error("the body is empty") else . end
  | $body[:$max] as $text
  | {
      schema_version: 1,
      article_id: $article_id,
      url: $url,
      source: {
        site_name: "Test Stub",
        feed_url: "https://test.scroll-it.site/feed.xml"
      },
      title: $title,
      author: null,
      published_at: $now,
      crawled_at: $now,
      content: {
        text: $text,
        char_count: ($text | length),
        truncated: ($original > $max),
        original_char_count: $original
      }
    }')

truncated=$(jq -r '.content.truncated' <<<"$message")
chars=$(jq -r '"\(.content.char_count)/\(.content.original_char_count)"' <<<"$message")

if $dry_run; then
  printf '%s\n' "$message"
  echo "dry run: truncated=${truncated}, chars=${chars}, not sent" >&2
  exit 0
fi

if [ "$truncated" = "true" ]; then
  target=$DLQ_NAME
else
  target=$QUEUE_NAME
fi

# Passed as a file: a long body exceeds the 128 KiB limit on one argument.
body_file=$(mktemp)
trap 'rm -f "$body_file"' EXIT
printf '%s' "$message" >"$body_file"

queue_url=$(aws sqs get-queue-url --queue-name "$target" --query QueueUrl --output text)
message_id=$(aws sqs send-message --queue-url "$queue_url" \
  --message-body "file://${body_file}" --query MessageId --output text)

{
  echo "Sent ${message_id} to ${target}"
  echo "  article_id ${article_id}"
  echo "  chars      ${chars} (truncated=${truncated})"
} >&2
