variable "project" {
  description = "Project name, used as a resource name prefix and as the `project` tag."
  type        = string
  default     = "scrolit"
}

variable "stage" {
  description = "Deployment stage, used as the `stage` tag."
  type        = string
  default     = "dev"
}

variable "region" {
  description = "AWS region to deploy into."
  type        = string
  default     = "ap-northeast-2"
}

variable "domain_name" {
  description = "Domain the Route 53 hosted zone is created for. The registrar (gabia) must point its name servers at the zone."
  type        = string
  default     = "scroll-it.site"
}

variable "github_owner" {
  description = "GitHub owner (organization or user) that owns the repository."
  type        = string
  default     = "ScrolIT"
}

variable "github_owner_id" {
  description = <<-EOT
    Numeric ID of `github_owner`, used by GitHub's immutable OIDC `sub` format
    ("repo:OWNER@OWNER-ID/REPO@REPO-ID:..."). Repositories created after
    2026-07-15 use that format by default, and it cannot be turned off.
    Set to "" to fall back to the legacy name-only format.
    Look it up with: gh api orgs/<owner> --jq .id
  EOT
  type        = string
  default     = "323919827"
}

variable "create_oidc_provider" {
  description = <<-EOT
    Create the GitHub Actions OIDC provider. Set to false when the account
    already has one (only one provider per URL is allowed per account);
    the existing provider is then looked up instead.
  EOT
  type        = bool
  default     = false
}

variable "app_github_repo" {
  description = "GitHub repository allowed to assume the app deploy role."
  type        = string
  default     = "private"
}

variable "app_github_repo_id" {
  description = <<-EOT
    Numeric ID of `app_github_repo`, used by the immutable OIDC `sub` format.
    Set to "" to fall back to the legacy name-only format.
    Look it up with: gh api repos/<owner>/<repo> --jq .id
  EOT
  type        = string
  default     = "1260239833"
}

variable "app_github_subject_patterns" {
  description = <<-EOT
    OIDC `sub` claim patterns allowed to assume the app deploy role,
    relative to `var.app_github_repo`.

    Note that the `sub` claim carries no review state, so "only after a PR is
    approved" cannot be expressed here. The default allows only workflows
    running on `main`, i.e. after a merge. To gate on human approval, create a
    GitHub Environment with required reviewers and add
    "environment:<name>" instead of (or alongside) the ref pattern.
  EOT
  type        = list(string)
  default     = ["ref:refs/heads/main"]
}

variable "app_ssm_documents" {
  description = "SSM documents the app deploy role may run via ssm:SendCommand."
  type        = list(string)
  default     = ["AWS-RunShellScript"]
}

variable "ecr_image_tag_mutability" {
  description = "Whether image tags in the ECR repositories can be overwritten (`MUTABLE` or `IMMUTABLE`)."
  type        = string
  default     = "MUTABLE"

  validation {
    condition     = contains(["MUTABLE", "IMMUTABLE"], var.ecr_image_tag_mutability)
    error_message = "ecr_image_tag_mutability must be either MUTABLE or IMMUTABLE."
  }
}

variable "ecr_force_delete" {
  description = "Allow `terraform destroy` to delete the ECR repositories even if it still contains images."
  type        = bool
  default     = false
}

variable "ecr_untagged_expiry_days" {
  description = "Days after which untagged images in the ECR repository are expired."
  type        = number
  default     = 7
}

variable "ecr_max_image_count" {
  description = "Maximum number of images kept in the ECR repository."
  type        = number
  default     = 20
}

variable "crawler_ecr_untagged_keep_count" {
  description = "Untagged images kept in the crawler Lambda's ECR repository. Only untagged images are ever expired there, by count and never by age (see ecr.tf)."
  type        = number
  default     = 3
}

variable "summarizer_ecr_untagged_keep_count" {
  description = "Untagged images kept in the summarizer Lambda's ECR repository. Only untagged images are ever expired there, by count and never by age (see ecr.tf)."
  type        = number
  default     = 3
}

variable "daily_budget_limit_usd" {
  description = "Daily cost limit in USD for resources tagged with this project. Crossing it only sends a notification; nothing is stopped."
  type        = number
  default     = 5
}

variable "budget_alert_emails" {
  description = "Email addresses notified by the daily budget. No default, so the address stays out of the repository; pass it with TF_VAR_budget_alert_emails='[\"you@example.com\"]'."
  type        = list(string)

  validation {
    condition     = length(var.budget_alert_emails) > 0
    error_message = "At least one email address is required for the budget notifications."
  }
}
