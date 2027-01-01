#!/usr/bin/env bash
# Writes the OpenRouter API key to the SSM SecureString parameter created with
# a placeholder by summarizer.tf, outside Terraform so the key never enters
# the state file. Run with admin credentials after `terraform apply`.
#
#   ./put-openrouter-api-key.sh --file /path/to/key
#   ./put-openrouter-api-key.sh --rotate --file /path/to/key
#   ./put-openrouter-api-key.sh < /path/to/key
set -euo pipefail

placeholder=unset
region=ap-northeast-2
rotate=false
key_file=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --rotate)
      rotate=true
      shift
      ;;
    --file)
      [ "$#" -ge 2 ] || { echo "usage: $0 [--rotate] [--file <path>]" >&2; exit 2; }
      key_file="$2"
      shift 2
      ;;
    *)
      echo "usage: $0 [--rotate] [--file <path>]" >&2
      exit 2
      ;;
  esac
done

cd "$(dirname "$0")"

name=$(terraform output -raw openrouter_api_key_parameter)

current=$(aws ssm get-parameter --region "$region" --name "$name" \
  --with-decryption --query 'Parameter.Value' --output text)

if [ "$current" != "$placeholder" ] && [ "$rotate" != true ]; then
  {
    echo "error: ${name} already holds a key."
    echo "To replace it, run: $0 --rotate [--file <path>]"
  } >&2
  exit 1
fi

if [ -n "$key_file" ]; then
  api_key=$(tr -d '\r\n' < "$key_file")
else
  if [ -t 0 ]; then
    read -rsp "OpenRouter API key: " api_key
    echo >&2
  else
    IFS= read -r api_key
  fi
  api_key=$(printf '%s' "$api_key" | tr -d '\r\n')
fi

if [ -z "$api_key" ]; then
  echo "error: empty OpenRouter API key" >&2
  exit 1
fi

# Pass the value through a private JSON file rather than --value so it stays
# out of process arguments.
work_dir=$(mktemp -d)
trap 'rm -rf "$work_dir"' EXIT
umask 077

python3 - "$name" "$api_key" "$work_dir/input.json" <<'PY'
import json
import sys
name, value, out_path = sys.argv[1:4]
with open(out_path, "w", encoding="utf-8") as f:
    json.dump({"Name": name, "Value": value, "Type": "SecureString", "Overwrite": True}, f)
PY

version=$(aws ssm put-parameter --region "$region" \
  --cli-input-json "file://${work_dir}/input.json" \
  --query 'Version' --output text)

echo "Wrote OpenRouter API key to ${name} (version ${version})." >&2
