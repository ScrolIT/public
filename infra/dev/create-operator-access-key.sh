#!/usr/bin/env bash
# Issues an access key for an IAM user of this configuration outside
# Terraform, so the secret never reaches the state file. Run it with admin
# credentials after `terraform apply` has created the user.
#
#   ./create-operator-access-key.sh <user-output> <profile> > key.txt
#
# <user-output> is the name of the Terraform output that holds the user name;
# the script reads it from this directory, so it works from any directory.
# <profile> is the profile name the key is printed under.
#
#   # Dev operator (iam_operator_user.tf), for scripts/dev-shell.sh
#   ./create-operator-access-key.sh dev_operator_user_name scrolit-dev > operator-key.txt
#
#   # Poller (iam_poller_user.tf), for the poller container
#   ./create-operator-access-key.sh poller_user_name scrolit-poller > poller-key.txt
#
# The key is written to stdout as a ~/.aws/credentials profile and everything
# else goes to stderr. AWS returns the secret only this once; if it is lost,
# delete the key and run this again.
set -euo pipefail

if [ "$#" -ne 2 ]; then
  {
    echo "usage: $0 <user-output> <profile> > key.txt"
    echo "  $0 dev_operator_user_name scrolit-dev > operator-key.txt"
    echo "  $0 poller_user_name scrolit-poller > poller-key.txt"
  } >&2
  exit 2
fi

user_output=$1
profile=$2
region=ap-northeast-2

cd "$(dirname "$0")"

user=$(terraform output -raw "$user_output")

# IAM allows at most two access keys per user.
existing=$(aws iam list-access-keys --user-name "$user" \
  --query 'AccessKeyMetadata[].[AccessKeyId,Status,CreateDate]' --output text)
count=$(grep -c . <<<"$existing" || true)

if [ "$count" -ge 2 ]; then
  {
    echo "error: ${user} already has two access keys, the most IAM allows:"
    echo "$existing"
    echo "Delete one first:"
    echo "  aws iam delete-access-key --user-name ${user} --access-key-id <id>"
  } >&2
  exit 1
fi

out=$(aws iam create-access-key --user-name "$user" \
  --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text)
read -r key_id secret <<<"$out"

cat <<EOF
[${profile}]
aws_access_key_id = ${key_id}
aws_secret_access_key = ${secret}
EOF

{
  echo "Issued ${key_id} for ${user}."
  echo "Add the profile above to ~/.aws/credentials, and this to ~/.aws/config:"
  echo "  [profile ${profile}]"
  echo "  region = ${region}"
  if [ "$count" -eq 1 ]; then
    echo "The previous key is still active. Once the new one works, delete it:"
    echo "$existing"
    echo "  aws iam delete-access-key --user-name ${user} --access-key-id <id>"
  fi
} >&2
