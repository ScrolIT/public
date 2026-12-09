# Repository guidance

This repository contains ScrolIT's backend, frontend prototype, news processing pipeline, AWS infrastructure, and presentation materials.

## Shared instructions

Reuse the existing instructions rather than maintaining separate copies for each coding agent. Before reading or changing files in a scope below, read its guide and follow it as project instructions, including when starting from the repository root:

| Scope | Required guide |
| --- | --- |
| `infra/` and its Terraform configurations | `infra/CLAUDE.md` |
| `report/` and presentation materials | `report/CLAUDE.md` |
| `rss_feed_collector/` | `rss_feed_collector/AGENTS.md` |

Treat references to Claude Code in these guides as references to the agent doing the work. More specific directory instructions apply within their scope; explicit user instructions take precedence.

Read the relevant component README and actual implementation before making changes. Use its documented validation commands and report any checks that could not run. Keep changes focused on the requested task and preserve unrelated working tree changes.

## Commits and infrastructure changes

- Do not create or amend commits proactively. Commit only when the user explicitly asks you to commit; a request to implement or fix something alone is not permission to commit.
- Do not proactively execute infrastructure mutations, including `terraform apply`, `terraform destroy`, cloud resource updates, image pushes, or deployments. Prepare implementation, validation results, plans, and commands first. Execute the relevant operation when the user explicitly asks you to do it, such as "apply", "deploy", or "push the image"; no separate exception to these instructions is needed.
- If the user says they performed an operation themselves, inspect its result as needed and do not repeat it unless asked. Read-only infrastructure inspection and local code/configuration edits are allowed. These rules override execution instructions in the shared Claude guides.

## Progress records

Read progress records only when needed for the requested task.

Progress records are dated snapshots, not proof of current implementation. Verify relevant claims against the checked-out code. Before updating records, read `report/2026-09-16-progress/contexts/README.md`; preserve the baseline and record changes in the appropriate dated file.

## Configuration reuse

Do not treat Claude-specific settings files as Codex configuration or execute their hooks automatically. Use the current environment's tools and approval rules for commands and external integrations. Never copy credentials or local permission grants into shared agent configuration.
