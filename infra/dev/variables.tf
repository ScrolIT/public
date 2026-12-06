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

variable "vpc_cidr" {
  description = "CIDR block for the VPC."
  type        = string
  default     = "10.0.0.0/16"
}

variable "public_subnet_cidr" {
  description = "CIDR block for the public subnet."
  type        = string
  default     = "10.0.1.0/24"
}

variable "availability_zone" {
  description = "Availability zone for the public subnet."
  type        = string
  default     = "ap-northeast-2a"
}

variable "instance_type" {
  description = "EC2 instance type (arm64 / Graviton)."
  type        = string
  default     = "t4g.small"
}

variable "origin_http_port" {
  description = "Port the dev server listens on for HTTP from CloudFront. Only CloudFront's origin-facing addresses may reach it."
  type        = number
  default     = 80
}

variable "root_volume_size" {
  description = "Root EBS volume size in GiB."
  type        = number
  default     = 16
}

variable "hibernation_enabled" {
  description = "Whether the instance is launched with hibernation enabled. The instance type must support it (t4g.small does) and root_volume_size must leave room for a RAM image."
  type        = bool
  default     = true
}

variable "domain_name" {
  description = "Domain of the Route 53 hosted zone created in bootstrap/route53.tf."
  type        = string
  default     = "scroll-it.site"
}

variable "subdomain" {
  description = "Label under domain_name the dev server is served on, e.g. \"dev\" for dev.scroll-it.site."
  type        = string
  default     = "dev"
}

variable "alarm_emails" {
  description = "Email addresses notified when the news DLQ holds a message. No default, so the address stays out of the repository; set it in terraform.tfvars, copied from terraform.tfvars.example."
  type        = list(string)

  validation {
    condition     = length(var.alarm_emails) > 0
    error_message = "At least one email address is required for the news DLQ alarm."
  }
}

variable "app_log_retention_days" {
  description = "Days CloudWatch Logs keeps the dev server's container logs (logs.tf). Must be one of the values CloudWatch Logs accepts, such as 7, 14 or 30."
  type        = number
  default     = 14
}

variable "app_log_dashboard_sharing_role_name" {
  description = "Name of the IAM role the CloudWatch console created when the app log dashboard (dashboard.tf) was shared, such as CWDBSharing-ReadOnlyAccess-XXXXXXXX. Leave null until the dashboard is shared; the log read policy is attached only when this is set."
  type        = string
  default     = "CWDBSharing-ReadOnlyAccess-FAAXY9RC"
}

variable "crawler_schedule_expression" {
  description = "EventBridge Scheduler expression for the crawler Lambda (crawler.tf), such as rate(1 hour) or cron(0 * * * ? *)."
  type        = string
  default     = "rate(1 hour)"
}

variable "crawler_schedule_enabled" {
  description = "Whether the crawler schedule runs. Off by default: the news queue keeps a message for 14 days, and an article the crawler has sent is never sent again, so articles crawled while the poller is not running are lost once they expire."
  type        = bool
  default     = false
}

variable "crawler_max_per_feed" {
  description = "Newest entries the crawler looks at per feed in each run. The busiest feeds post up to about 8 an hour (2026-10-29), so 10 keeps up with an hourly schedule. Entries already sent cost one DynamoDB read and no page fetch."
  type        = number
  default     = 10
}

variable "crawler_memory_mb" {
  description = "Memory of the crawler Lambda in MB. Lambda scales CPU with it, which the article text extraction uses."
  type        = number
  default     = 1024
}

variable "crawler_timeout_seconds" {
  description = "Timeout of the crawler Lambda in seconds. A run of 60 feeds takes about 20 seconds; the first run after an empty seen table fetches more article pages."
  type        = number
  default     = 600
}

variable "crawler_log_retention_days" {
  description = "Days CloudWatch Logs keeps the crawler Lambda's logs. Must be one of the values CloudWatch Logs accepts, such as 14, 30 or 90. 90 keeps enough runs to compare feed results before and after a crawler change."
  type        = number
  default     = 90
}

variable "news_store_timeout_seconds" {
  description = "Timeout of the news store Lambda in seconds. A batch of up to 5 messages is posted one by one with an 8-second request timeout. The news-summarized queue's visibility timeout (300 s) must stay at least six times this, as AWS recommends for SQS event source mappings."
  type        = number
  default     = 45
}

variable "news_store_log_retention_days" {
  description = "Days CloudWatch Logs keeps the news store Lambda's logs. Must be one of the values CloudWatch Logs accepts, such as 7, 14 or 30."
  type        = number
  default     = 14
}

variable "internal_api_path" {
  description = "Path of the backend's internal API that stores one summarized article (GitHub issue #21). The function calls it through CloudFront on the dev domain."
  type        = string
  default     = "/internal/news"
}

variable "internal_api_token_header" {
  description = "Request header that carries the shared token to the internal API. Must match what the backend checks."
  type        = string
  default     = "X-Internal-Token"
}

variable "powertools_layer_arn" {
  description = "AWS-managed Powertools for AWS Lambda (Python) layer for Python 3.13 on x86_64. The ARN is published by AWS (account 017000801446 is AWS's, not ours); bump the trailing version deliberately."
  type        = string
  default     = "arn:aws:lambda:ap-northeast-2:017000801446:layer:AWSLambdaPowertoolsPythonV3-python313-x86_64:41"
}
