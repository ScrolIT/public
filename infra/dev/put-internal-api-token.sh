#!/usr/bin/env bash
# Writes a random internal API token to the SSM parameter that news_store.tf
# creates with a placeholder, outside Terraform, so the value never reaches
# the state file. Run it with admin credentials after `terraform apply`.
#
#   ./put-internal-api-token.sh            # first time, replaces the placeholder
#   ./put-internal-api-token.sh --rotate   # replaces a token already in use
#
# The parameter name is read from the internal_api_token_parameter output of
# this directory, so it works from any directory. The token is never printed;
# read it back with get-parameter --with-decryption when you need it.
set -euo pipefail

placeholder=unset
region=ap-northeast-2

rotate=false
case "${1-}" in
  "") ;;
  --rotate) rotate=true ;;
  *)
    echo "usage: $0 [--rotate]" >&2
    exit 2
    ;;
esac

cd "$(dirname "$0")"

name=$(terraform output -raw internal_api_token_parameter)

current=$(aws ssm get-parameter --region "$region" --name "$name" \
  --with-decryption --query 'Parameter.Value' --output text)

# Overwriting a token in use makes the backend and the function disagree
# until both read the new value, so it takes an explicit flag.
if [ "$current" != "$placeholder" ] && [ "$rotate" != true ]; then
  {
    echo "error: ${name} already holds a token."
    echo "To replace it, run: $0 --rotate"
  } >&2
  exit 1
fi

# Pass the value through a private file rather than --value, so it does not
# show up in the process list.
work_dir=$(mktemp -d)
trap 'rm -rf "$work_dir"' EXIT
umask 077

token=$(openssl rand -hex 32)
cat >"$work_dir/input.json" <<EOF
{"Name": "${name}", "Value": "${token}", "Type": "SecureString", "Overwrite": true}
EOF

version=$(aws ssm put-parameter --region "$region" \
  --cli-input-json "file://${work_dir}/input.json" \
  --query 'Version' --output text)

{
  echo "Wrote a new token to ${name} (version ${version})."
  if [ "$rotate" = true ]; then
    echo "The news store Lambda reads it again after its next 401."
    echo "Make sure the backend reads the new value as well."
  fi
} >&2
