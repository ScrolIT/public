# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in the `infra/` directory.

Terraform for the ScrolIT dev server on AWS, in `ap-northeast-2`. It lives in `infra/` of the application repository (`ScrolIT/private`); the application code and its deploy scripts live outside this directory. It was merged in from the now-archived `ScrolIT/infra` repository.

## Writing conventions

- **Never write the AWS account ID** in code, comments, docs, or commit messages. Derive it at plan time from `data.aws_caller_identity.current.account_id`, and write ARNs by interpolating that value rather than pasting a literal. When a value must be shown in prose, mask it as `<account-id>`.
- **Code comments are written in English**, including comments in `.tf` files and shell scripts. The READMEs are written in Korean; keep them that way. Keep this file in English.

## Branch and commit naming

Branch names and commit messages draw their type from the same set: `feat`, `fix`, `refactor`, `docs`, `chore`, `ci`. Pick the one that matches the purpose of the change.

- Branch: `<type>/<summary>`, for example `refactor/move-ecr-to-bootstrap` or `feat/add-alb`. Never prefix a branch with a tool name such as `claude/`.
- Commit: a single line, `<type>(<scope>): <summary>`, with no body and no trailers. The scope is the config directory (`dev`, `bootstrap`); omit it for repository-wide changes.
- Split changes with different purposes into separate commits.

## Two configurations, both applied locally

| Directory | State key | Who applies it |
| --- | --- | --- |
| `bootstrap/` | `bootstrap/terraform.tfstate` | A person, locally, with admin credentials |
| `dev/` | `dev/terraform.tfstate` | A person, locally, with admin credentials |

Both configs share one S3 bucket and differ only in the key. Apply `bootstrap/` first, because `dev/` looks up the hosted zone it creates. People apply Terraform locally. The workflows in the repository root's `.github/workflows/` deploy the backend and update code on the existing crawler and news store Lambdas. The power workflows stop or start the dev instance and toggle the news store's event source mapping.

`bootstrap/` creates the IAM role `scrolit-github-actions-app-deploy` (`app_deploy_role.tf`). The workflows of this repository (`ScrolIT/private`) assume it through the GitHub OIDC provider to push images to ECR, run deploy commands on the dev instance through SSM SendCommand, update the two existing Lambda functions, and deploy the frontend build to S3 and CloudFront. Apply `bootstrap/` with the news store permissions before the first news store deployment. `dev/frontend.tf` attaches one inline policy to this role for reading `/scrolit/dev/frontend-bucket` and `/scrolit/dev/cloudfront-distribution-id`, syncing the frontend S3 bucket, and invalidating the dev CloudFront distribution.

A second role, `scrolit-github-actions-dev-instance-power` (`dev_instance_power_role.tf`), reuses the app deploy role's trust policy document, so both always trust the same `sub` and `aud`. It may only `ec2:StopInstances` and `ec2:StartInstances`, on instances carrying the `project` and `stage` tags (`aws:ResourceTag/...`), plus `ec2:DescribeInstances` on `*` so workflows can poll the instance state until a stop or start finishes. `dev/news_store.tf` attaches one more inline policy to it: `lambda:UpdateEventSourceMapping` and `lambda:GetEventSourceMapping` (so the wake and hibernate workflows can wait for `Enabled` or `Disabled`) on the news store's mapping and `ssm:GetParameter` on the parameter holding its UUID.

The ECR repositories (`bootstrap/ecr.tf`) also live in `bootstrap/`, because the app deploy policy references the dev repository's ARN and the images must survive a `destroy` of `dev/`. `dev/` only pulls: the instance through `AmazonEC2ContainerRegistryReadOnly` on its role, the crawler Lambda through the repository policy on `scrolit/dev/crawler`.

## Commands

The state bucket name is not in the code. It lives in `infra/backend.hcl`, which Git ignores because the name contains the account ID; copy it from `backend.hcl.example`. The backend is a partial configuration, so `init` needs that file passed in.

```bash
# the same in each directory; apply bootstrap/ before dev/
cd bootstrap   # or dev
terraform init -backend-config=../backend.hcl
terraform apply
```

There are no tests. There are two checks, and both should be run in both directories before pushing.

```bash
terraform fmt -check -recursive    # on failure: terraform fmt -recursive
terraform validate
```

## Cross-file invariants

These span several files, so changing one side alone breaks the other.

**Each source queue has its own DLQ, named `<source queue>-dlq`.** `dev/sqs.tf` keeps three settings in step for each: the source queue's redrive policy, the DLQ's redrive allow policy (its own source only), and the not-empty alarm. The crawler sends over-length articles straight to the crawled one, so `NEWS_DLQ_URL` and the `sqs:SendMessage` grant in `dev/crawler.tf` must name the same queue, and `summary-pipeline/crawler/send-test-message.sh` and `summary-pipeline/poller/scripts/redrive-dlq.sh` build its name from the source queue's. SQS cannot rename a queue: changing a `name` in Terraform deletes the queue with its messages.

**Every pipeline alarm sends both `ALARM` and `OK` to the one incident.io topic, `${var.project}-${var.stage}-incident-io-alarms`.** `dev/alerting.tf` (GitHub issue #81) defines the topic and its HTTPS subscription. incident.io pairs the two states by `AlarmName`: without `ok_actions` an alert never resolves, and renaming an alarm orphans its open alert and drops it from its alert rule without any error. A new or renamed alarm therefore changes four places together: both actions, the severity tag that starts `alarm_description` (`[Urgent]`, `[Review]`, `[Info]`, then `Impact:`, `First action:` and `Dashboard:`, which the message template shows), the alert rule in incident.io, and `report/2026-12-19-postmortem/current-alarm-list.md`. Keep `raw_message_delivery = false`, and do not encrypt the topic with `alias/aws/sns`, which CloudWatch cannot publish to. There is no email path; do not add one back. The fallback toggle in `dev/summarizer.tf` listens to EventBridge, not to this topic, so keep the two independent.

**The incident.io endpoint contains a token.** It comes only from the sensitive `var.incident_io_sns_endpoint` in the ignored `terraform.tfvars`. Never write it in code, docs, outputs, or commit messages, and do not print it: the state, saved plan files, and the default output of `aws sns list-subscriptions-by-topic` all contain it in plain text, so query named fields other than `Endpoint`. `dev/send-alarm-to-incident-io.sh` publishes an alarm to the topic by hand in CloudWatch's own message format, for alarms that were in `ALARM` before the switch.

**The `project` and `stage` tags are used for access control.** `default_tags` in `dev/provider.tf` applies them, and the `ssm:SendCommand` conditions in `app_deploy_role.tf` (`ssm:resourceTag/project`, `ssm:resourceTag/stage`) and the stop/start conditions in `dev_instance_power_role.tf` (`aws:ResourceTag/project`, `aws:ResourceTag/stage`) use them to narrow the target instances. Renaming either tag key breaks application deploys and instance stop/start. Put only the `Name` tag on individual resources and keep shared tags in `default_tags`.

**The ECR repository is named `${var.project}/${var.stage}`.** `bootstrap/ecr.tf` creates it and `bootstrap/app_deploy_role.tf` refers to `aws_ecr_repository.dev.arn`, so the policy follows a rename automatically. The name is still spelled out as a literal in `dev/README.md` and `bootstrap/README.md`.

**The crawler ECR repository is named `${var.project}/${var.stage}/crawler` and its function `${var.project}-${var.stage}-crawler`.** `bootstrap/ecr.tf` creates the repository, and `dev/crawler.tf` looks it up by name to set the function's image. The repository policy in `bootstrap/ecr.tf` lets Lambda pull only for the function ARN it builds in `local.crawler_function_arn`, which must match `local.crawler_name` in `dev/crawler.tf`; renaming either side alone makes the function fail to pull its image. The function can only be created once an image tagged `latest` is in the repository. The crawler repository's lifecycle policy expires untagged images by count only and never tagged ones, because Lambda keeps fetching its image from ECR and goes `Failed` once it is deleted; this relies on the deploy steps in `dev/README.md` moving the `deployed` tag onto the function's image after every update, and on tags staying `MUTABLE`.

**The summarizer ECR repository is named `${var.project}/${var.stage}/summarizer` and its function `${var.project}-${var.stage}-summarizer`.** `bootstrap/ecr.tf` creates the repository with the same `latest`/`deployed` lifecycle and `aws:sourceArn` Lambda pull policy (`local.summarizer_function_arn` matching `local.summarizer_name` in `dev/summarizer.tf`), and `dev/summarizer.tf` creates the function alongside a disabled SQS event source mapping on `news` and the write-only SSM parameter `/${var.project}/${var.stage}/openrouter-api-key` (populated outside Terraform by `dev/put-openrouter-api-key.sh`), and grants `aws_iam_role.dev_server` read access to that parameter for backend article embedding backfill. `dev/summarizer.tf` also defines the hysteresis fallback ON/OFF alarms (`${local.summarizer_name}-fallback-on` and `${local.summarizer_name}-fallback-off`), EventBridge rule (`${local.summarizer_fallback_toggle_name}-alarm`, controlled by `var.summarizer_fallback_auto_toggle_enabled`, off by default), and standalone ZIP Lambda `${local.summarizer_name}-fallback-toggle` packaged from `summary-pipeline/poller/poller/fallback_toggle.py`.

**The instance ID parameter is named `/${var.project}/${var.stage}/instance-id`.** `dev/ec2.tf` writes it, and `local.dev_instance_id_parameter_arn` in `bootstrap/app_deploy_role.tf` builds the same name for the `ssm:GetParameter` grants on both roles. Renaming it on one side alone denies the lookup.

**The container log group is named `/${var.project}/${var.stage}/app`.** `dev/logs.tf` creates it and grants the instance role write access to it alone, and `awslogs-group` in the repository root's `docker-compose.dev.yml` spells the name out as a literal. The role has no `logs:CreateLogGroup`, so a rename on one side alone, or deploying that compose file before applying `dev/`, keeps the containers from starting. The dashboard in `dev/dashboard.tf` splits that group by stream name prefix, which is the awslogs `tag` in `docker-compose.dev.yml` (`<container name>/<container id>`) with the names from `container_name` in `docker-compose.yml`; renaming a container or changing the tag empties its widget.

**The local poller's and model server's log groups are named `/${var.project}/${var.stage}/poller` and `/${var.project}/${var.stage}/llm`.** `dev/logs.tf` creates them, `dev/iam_poller_user.tf` grants the poller user `logs:CreateLogStream` and `logs:PutLogEvents` on these two alone, and `summary-pipeline/fluent-bit/fluent-bit.yaml` spells both names out as literals. The user has no `logs:CreateLogGroup`, so after a rename on one side alone, or before `dev/` is applied, Fluent Bit retries without delivering anything and no alarm fires. The poller table in `dev/pipeline_dashboard.tf` reads the JSON fields written by `summary-pipeline/poller/poller/main.py` and `logs.py`, and the model server table matches the line prefix written by `summary-pipeline/llm/log-writer.sh`.

**The runtime error metric filters depend on field values written by the summarizer code.** `dev/runtime_errors.tf` (GitHub issue #87) matches `event` (`poller_failure` from `summary-pipeline/poller/poller/main.py`, `poller_paused` from `breaker.py`, `summarizer_failure` from `lambda_handler.py`) and the `error_code` values in `errors.py`; renaming either on one side alone empties the metric without any error, and the alarm stays `OK`. `tests/test_failure_logs.py` and `tests/test_lambda_logs.py` repeat the conditions, so change them together and check new patterns with `aws logs test-metric-filter`. Each failed receive must log exactly one failure line. The local poller has a single alarm, `poller-paused`: it logs `poller_paused` every five minutes while it receives nothing, which keeps the alarm, whose window is 30 minutes, in `ALARM`. Do not set `default_value` (it bills the metric while nothing fails) or `dimensions` with `article_id`, `message_id`, or URLs (one metric per value). The Lambda's lines only match while the whole log event is JSON: `configure_lambda_logging` in `logs.py` replaces the runtime handler's formatter and supplies the newline that handler does not add. `UNKNOWN` has a metric but deliberately no alarm until its threshold is decided from real logs.

**The crawler Lambda uses x86_64 independently of the EC2 architecture.** Build its image with `--platform linux/amd64 --provenance=false`. When migrating architectures, update the image and architecture together with `aws lambda update-function-code --architectures x86_64`, then reconcile Terraform state.

**The news store Lambda's code and configuration have separate owners.** The function name `${var.project}-${var.stage}-news-store` in `dev/news_store.tf` must match `local.news_store_function_arn` in `bootstrap/app_deploy_role.tf` and the target in `.github/workflows/deploy-news-store.yml`. Both ZIPs contain only `summary-pipeline/storer/storer/handler.py` at the archive root. Terraform's `archive_file` writes the initial ZIP to `dev/.build/` for function creation. After creation, Terraform ignores `filename` and `source_code_hash`, and the workflow uploads ZIP updates and verifies their code hash. The Powertools layer and the runtime's boto3 supply the handler's dependencies.

**The news store Lambda's configuration spans several files.** `dev/news_store.tf` creates the SSM parameters `/${var.project}/${var.stage}/internal-api-token` and `/${var.project}/${var.stage}/news-store-mapping-uuid`; the second is spelled out in the repository root's `.github/workflows/hibernate-dev.yml` and `wake-dev.yml`, and the backend reads the first. The same file looks up the bootstrap role `${var.project}-github-actions-dev-instance-power` by name to attach the mapping toggle policy, so renaming that role means applying `dev/` again. The handler publishes metrics through EMF, and `local.news_store_namespace` in `dev/news_store.tf` (used by the `StoreFailed` alarm there and by `dev/pipeline_dashboard.tf`) and the metric names in both files must match the constants at the top of `handler.py`; EMF does not check names, so a rename on one side alone leaves the alarm and graphs empty without any error. The function's `MAX_RECEIVE_COUNT` is read from the summarized queue's redrive policy in `dev/sqs.tf`. The event source mapping ignores `enabled` after creation: people and the power workflows own that state. The token parameter gets its placeholder through the write-only `value_wo`, which also stops the provider from reading the real token (written by `dev/put-internal-api-token.sh`) back into the state; switching it back to `value`, even with `ignore_changes`, puts the token in the state on the next refresh.

**`t4g.small` is Graviton (arm64).** The AMI in `dev/ec2.tf` comes from the SSM parameter `/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64`. Switching to an x86_64 instance type means switching that parameter path as well.

**The Route 53 hosted zone lives in `bootstrap/`, and `dev/` only adds records to it.** `bootstrap/route53.tf` creates the zone for `var.domain_name` (`scroll-it.site`), and its four name servers are entered by hand at the registrar, gabia. Recreating the zone assigns new name servers and breaks the delegation until gabia is updated. `dev/` looks the zone up by name, so `domain_name` must match in both `variables.tf` files. The ACM certificate in `dev/acm.tf` is validated through the zone, so `dev/` cannot be applied until the delegation is in place.

**Inbound traffic reaches the instance only through CloudFront.** `dev/cloudfront.tf` routes `/api/*`, `/internal/*`, and `/actuator/*` to the instance's private IP through a VPC origin over HTTP on `var.origin_http_port` (80), and the security group allows that port only from the `com.amazonaws.global.cloudfront.origin-facing` prefix list. The public IP is kept for outbound traffic only. All other paths go to the frontend S3 bucket (`dev/frontend.tf`) through OAC with a viewer-request CloudFront Function (`${var.project}-${var.stage}-frontend-spa-rewrite`) that rewrites extensionless paths to `/index.html`; do not use distribution-wide `custom_error_response`, which would turn backend 403/404 responses into 200 HTML. The viewer certificate must be in `us-east-1`, which is why `dev/provider.tf` has the `aws.us_east_1` alias.

**The frontend deploy workflow shares parameter names and role lookup with `dev/frontend.tf`.** `dev/frontend.tf` writes `/${var.project}/${var.stage}/frontend-bucket` and `/${var.project}/${var.stage}/cloudfront-distribution-id`, and `.github/workflows/deploy-frontend.yml` reads both by literal name so the workflow never embeds the AWS account ID or CloudFront distribution ID. `dev/frontend.tf` looks up `bootstrap/`'s role `${var.project}-github-actions-app-deploy` by name to attach the S3/CloudFront/SSM deploy policy, so renaming that role means applying `dev/` again.

**Backend blocks cannot use variables.** That is why `region` and `key` in `versions.tf` are literals and only the bucket is passed through `-backend-config=../backend.hcl`. Changing `var.region` does not change the backend's region.

## Operational notes

- **The `sub` condition is the whole of the OIDC trust.** Which branch of this repository may assume the app deploy role is set by `app_github_subject_patterns` in `bootstrap/variables.tf`, defaulting to the `main` branch alone. These values should be reviewable, so change them in `variables.tf` rather than a `.tfvars` file, which `.gitignore` excludes.
- **The `sub` claim uses GitHub's immutable format**, `repo:OWNER@OWNER-ID/REPO@REPO-ID:<pattern>`, which appends the numeric owner and repository IDs so a rename or a delete-and-recreate cannot transfer the trust. Repositories created after 2026-07-15 use it by default and it cannot be disabled: writing `use_immutable_subject: false` to the OIDC customization API returns success and changes nothing. The IDs live in `github_owner_id` and `app_github_repo_id` in `bootstrap/variables.tf`; `app_deploy_role.tf` builds the subjects from them on top of `owner_ref` in `oidc.tf`, and clearing a variable falls back to the legacy name-only format. Pointing the role at a different repository means updating its ID too, or the trust silently stops matching.
- An account can hold only one OIDC provider per URL. When one already exists, leave `create_oidc_provider = false` and the existing provider is looked up instead.
- The instance has no SSH key and the security group allows only inbound 80 from CloudFront. Connect with `aws ssm start-session --target "$(terraform output -raw instance_id)"`. The session's default user is `ssm-user`, not `ec2-user`, so run `sudo docker` regardless of `dev/user_data.sh` adding `ec2-user` to the docker group.
- The AMI is looked up fresh on every plan, but `lifecycle.ignore_changes` on `aws_instance.dev_server` ignores `ami` and `associate_public_ip_address`, so neither a new AMI nor a stopped instance (which reads back without a public IP) forces a replacement. Upgrading the AMI means `terraform apply -replace=aws_instance.dev_server`, which loses the root volume's data. The `ami_id` output reads the instance, not the data source.
- `user_data.sh` runs only on first boot. Editing it does not re-run it on an existing instance.
- `.terraform.lock.hcl` is committed in both directories to pin provider versions. Commit it again after `terraform init -upgrade`.
