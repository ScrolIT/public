#!/usr/bin/env bash
# Deploy an already-pushed image by digest, then move its retention tag.
set -euo pipefail

: "${AWS_REGION:?Set AWS_REGION}"
: "${ECR_REPOSITORY:?Set ECR_REPOSITORY}"
: "${FUNCTION_NAME:?Set FUNCTION_NAME}"
: "${IMAGE_URI:?Set IMAGE_URI to an ECR image URI with a digest}"

digest="${IMAGE_URI##*@}"
if [[ "$IMAGE_URI" != *"/${ECR_REPOSITORY}@${digest}" || ! "$digest" =~ ^sha256:[a-f0-9]{64}$ ]]; then
  echo "IMAGE_URI must reference ECR_REPOSITORY by sha256 digest." >&2
  exit 1
fi

work_dir=$(mktemp -d)
trap 'rm -rf "$work_dir"' EXIT

# Fetch the manifest before changing Lambda, so missing images fail early.
aws --region "$AWS_REGION" ecr batch-get-image \
  --repository-name "$ECR_REPOSITORY" --image-ids "imageDigest=$digest" \
  --output json > "$work_dir/image.json"
# -j keeps the exact bytes: a trailing newline would change the digest and
# tag a different manifest than the one Lambda runs.
jq -ej '.images[0].imageManifest' "$work_dir/image.json" > "$work_dir/manifest.json"
media_type=$(jq -er '.images[0].imageManifestMediaType' "$work_dir/image.json")
manifest_digest="sha256:$(sha256sum "$work_dir/manifest.json" | cut -d' ' -f1)"
if [[ "$manifest_digest" != "$digest" ]]; then
  echo "Fetched manifest digest $manifest_digest does not match $digest." >&2
  exit 1
fi

# RevisionId prevents overwriting an intervening manual deployment.
revision=$(aws --region "$AWS_REGION" lambda get-function \
  --function-name "$FUNCTION_NAME" --query 'Configuration.RevisionId' --output text)
aws --region "$AWS_REGION" lambda update-function-code \
  --function-name "$FUNCTION_NAME" --image-uri "$IMAGE_URI" \
  --architectures x86_64 --revision-id "$revision" \
  --output json > "$work_dir/update.json"
aws --region "$AWS_REGION" lambda wait function-updated-v2 --function-name "$FUNCTION_NAME"
aws --region "$AWS_REGION" lambda get-function \
  --function-name "$FUNCTION_NAME" --output json > "$work_dir/function.json"
jq -e --arg uri "$IMAGE_URI" '
  .Code.ResolvedImageUri == $uri and
  .Configuration.State == "Active" and
  .Configuration.LastUpdateStatus == "Successful" and
  .Configuration.Architectures == ["x86_64"]
' "$work_dir/function.json" > /dev/null

# Keep the old deployed tag until the function is confirmed on the new image.
if ! aws --region "$AWS_REGION" ecr put-image \
  --repository-name "$ECR_REPOSITORY" --image-tag deployed \
  --image-manifest "file://$work_dir/manifest.json" \
  --image-manifest-media-type "$media_type" \
  --output json > "$work_dir/tag.json" 2> "$work_dir/tag-error.txt"; then
  if ! grep -q 'ImageAlreadyExistsException' "$work_dir/tag-error.txt"; then
    cat "$work_dir/tag-error.txt" >&2
    exit 1
  fi
elif ! jq -e --arg digest "$digest" '.image.imageId.imageDigest == $digest' "$work_dir/tag.json" > /dev/null; then
  echo "The deployed tag was attached to a different digest than $digest." >&2
  exit 1
fi

echo "Deployed $FUNCTION_NAME ($digest); deployed tag is protected."
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo "### Crawler deployment"
    echo "- Function: \`$FUNCTION_NAME\`"
    echo "- Digest: \`$digest\`"
    echo "- Commit: \`${GITHUB_SHA:-local}\`"
  } >> "$GITHUB_STEP_SUMMARY"
fi
