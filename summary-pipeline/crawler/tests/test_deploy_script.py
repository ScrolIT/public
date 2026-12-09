"""Exercise deployment ordering and failures with a fake AWS CLI, never AWS."""

import hashlib
import json
import os
from pathlib import Path
import subprocess

import pytest


SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "deploy-crawler.sh"
MANIFEST = '{"schemaVersion":2}'
DIGEST = "sha256:" + hashlib.sha256(MANIFEST.encode()).hexdigest()
IMAGE = "registry.example/scrolit/dev/crawler@" + DIGEST


@pytest.fixture
def deploy(tmp_path):
    fake = tmp_path / "aws"
    fake.write_text('''#!/usr/bin/env python3
import hashlib, json, os, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ["CALL_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
service, op = args[2:4]
mode = os.environ["TEST_MODE"]
if op == mode:
    sys.exit(1)
if service == "ecr" and op == "batch-get-image":
    manifest = os.environ["MANIFEST"] + (" " if mode == "manifest-mismatch" else "")
    print(json.dumps({"images": [{"imageManifest": manifest,
        "imageManifestMediaType": "application/vnd.docker.distribution.manifest.v2+json"}]}))
elif service == "lambda" and op == "get-function":
    if "--query" in args:
        print("original-revision")
    else:
        print(json.dumps({"Code": {"ResolvedImageUri": "wrong" if mode == "wrong-image" else os.environ["IMAGE_URI"]},
            "Configuration": {"State": "Active", "LastUpdateStatus": "Successful", "Architectures": ["x86_64"]}}))
elif op == "put-image":
    # Like ECR, the digest covers the uploaded bytes exactly.
    manifest = Path(args[args.index("--image-manifest") + 1].removeprefix("file://")).read_bytes()
    if mode in ("tag-error", "tag-exists"):
        print("ImageAlreadyExistsException" if mode == "tag-exists" else "AccessDeniedException", file=sys.stderr)
        sys.exit(1)
    digest = "sha256:" + ("b" * 64 if mode == "other-digest" else hashlib.sha256(manifest).hexdigest())
    print(json.dumps({"image": {"imageId": {"imageDigest": digest, "imageTag": "deployed"}}}))
else:
    print("{}")
''')
    fake.chmod(0o755)
    log = tmp_path / "calls.jsonl"

    def run(mode="success", image=IMAGE):
        env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"],
                   CALL_LOG=str(log), TEST_MODE=mode, IMAGE_URI=image, MANIFEST=MANIFEST,
                   AWS_REGION="ap-northeast-2", ECR_REPOSITORY="scrolit/dev/crawler",
                   FUNCTION_NAME="scrolit-dev-crawler", GITHUB_STEP_SUMMARY="")
        result = subprocess.run(["bash", str(SCRIPT)], env=env, text=True, capture_output=True)
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return result, calls

    return run


def test_deploy_uses_digest_and_revision_then_protects_the_verified_image(deploy):
    result, calls = deploy()
    assert result.returncode == 0, result.stderr
    assert [(c[2], c[3]) for c in calls] == [
        ("ecr", "batch-get-image"), ("lambda", "get-function"),
        ("lambda", "update-function-code"), ("lambda", "wait"),
        ("lambda", "get-function"), ("ecr", "put-image"),
    ]
    update = calls[2]
    assert update[update.index("--image-uri") + 1] == IMAGE
    assert update[update.index("--revision-id") + 1] == "original-revision"
    assert update[update.index("--architectures") + 1] == "x86_64"


@pytest.mark.parametrize("failure", ["batch-get-image", "update-function-code", "wait", "wrong-image"])
def test_failure_does_not_move_the_deployed_tag(deploy, failure):
    result, calls = deploy(failure)
    assert result.returncode != 0
    assert not any(c[3] == "put-image" for c in calls)


def test_manifest_with_another_digest_is_rejected_before_updating_lambda(deploy):
    result, calls = deploy("manifest-mismatch")
    assert result.returncode != 0
    assert [(c[2], c[3]) for c in calls] == [("ecr", "batch-get-image")]


def test_tag_on_another_digest_fails_the_deployment(deploy):
    result, _ = deploy("other-digest")
    assert result.returncode != 0
    assert "different digest" in result.stderr


def test_retry_accepts_an_already_protected_image(deploy):
    result, _ = deploy("tag-exists")
    assert result.returncode == 0, result.stderr


def test_other_tag_errors_are_not_hidden(deploy):
    result, _ = deploy("tag-error")
    assert result.returncode != 0
    assert "AccessDeniedException" in result.stderr


def test_mutable_image_tag_is_rejected_before_any_aws_call(deploy):
    result, calls = deploy(image="registry.example/scrolit/dev/crawler:latest")
    assert result.returncode != 0
    assert calls == []
