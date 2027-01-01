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

variable "incident_io_sns_endpoint" {
  description = "HTTPS endpoint of the incident.io AWS SNS alert source that receives every pipeline alarm (alerting.tf). It contains a token, so it has no default and must never be committed; set it in terraform.tfvars, copied from terraform.tfvars.example."
  type        = string
  sensitive   = true
  nullable    = false

  validation {
    condition     = can(regex("^https://[^[:space:]/]+/[^[:space:]]+$", var.incident_io_sns_endpoint))
    error_message = "incident_io_sns_endpoint must be the full https:// URL shown on the incident.io AWS SNS source, without spaces."
  }
}

variable "app_log_retention_days" {
  description = "Days CloudWatch Logs keeps the dev server's container logs (logs.tf). Must be one of the values CloudWatch Logs accepts, such as 7, 14 or 30."
  type        = number
  default     = 14
}

variable "poller_log_retention_days" {
  description = "Days CloudWatch Logs keeps the local poller's logs (logs.tf). Must be one of the values CloudWatch Logs accepts, such as 14, 30 or 90. A failed article can wait in the DLQ for up to 14 days, so 30 keeps its failure log readable for as long as the message exists."
  type        = number
  default     = 30
}

variable "llm_log_retention_days" {
  description = "Days CloudWatch Logs keeps the local model server's (llama-server) logs (logs.tf). Must be one of the values CloudWatch Logs accepts, such as 14, 30 or 90. Same default as the poller's, so both sides of a failure can be read together."
  type        = number
  default     = 30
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

variable "crawler_max_fail_attempts" {
  description = "Failed crawl runs after which an article is marked abandoned in the seen table and skipped on later runs. Matches the 3-hour window of the fetch-blocked alarm so a slow-posting site whose pages start returning 403 still trips the alarm before its article is abandoned."
  type        = number
  default     = 3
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

variable "summarizer_memory_mb" {
  description = "Memory of the OpenRouter summarizer Lambda in MB."
  type        = number
  default     = 512
}

variable "summarizer_timeout_seconds" {
  description = "Timeout of the OpenRouter summarizer Lambda in seconds. The code stops an article 30 seconds earlier. Must stay under the source queue's 1800s visibility timeout, or a message comes back while it is still being summarized. AWS recommends 6x; 3x is accepted here because the mapping takes one message at a time with capped concurrency, and a longer visibility timeout would also delay every retry. The summarizer-errors alarm window must be longer than this."
  type        = number
  default     = 600
}

variable "summarizer_log_retention_days" {
  description = "Days CloudWatch Logs keeps the summarizer Lambda's logs. The fallback runs only now and then, so its failures are often looked into weeks later."
  type        = number
  default     = 90
}

variable "summarizer_model" {
  description = "OpenRouter model ID used by the summarizer Lambda."
  type        = string
  default     = "google/gemma-4-26b-a4b-it"
}

variable "summarizer_provider_order" {
  description = "Comma-separated OpenRouter endpoint slugs for LLM_PROVIDER_ORDER."
  type        = string
  default     = "primeintellect/flex,coreweave/bf16"
}

variable "summarizer_fallback_max_concurrency" {
  description = "Maximum concurrent invocations for the main queue fallback SQS event source mapping."
  type        = number
  default     = 2

  validation {
    condition     = var.summarizer_fallback_max_concurrency >= 2
    error_message = "AWS SQS event source mappings require maximum_concurrency >= 2."
  }
}

variable "summarizer_fallback_auto_toggle_enabled" {
  description = "Whether EventBridge automatically toggles the main-queue fallback SQS mapping on hysteresis ON/OFF alarm events. Keep off until the OpenRouter API key parameter is populated and ready to activate."
  type        = bool
  default     = false
}

variable "summarizer_fallback_on_visible_threshold" {
  description = "ApproximateNumberOfMessagesVisible threshold at or above which the fallback ON alarm enables the main-queue fallback mapping."
  type        = number
  default     = 40
}

variable "summarizer_fallback_on_alarm_period_seconds" {
  description = "Evaluation period in seconds for the fallback ON alarm."
  type        = number
  default     = 300
}

variable "summarizer_fallback_on_alarm_evaluation_periods" {
  description = "Number of periods evaluated for the fallback ON alarm."
  type        = number
  default     = 2
}

variable "summarizer_fallback_on_alarm_datapoints_to_alarm" {
  description = "Number of breaching periods required before the fallback ON alarm enters ALARM."
  type        = number
  default     = 2
}

variable "summarizer_fallback_off_visible_threshold" {
  description = "ApproximateNumberOfMessagesVisible threshold at or below which the fallback OFF alarm disables the main-queue fallback mapping."
  type        = number
  default     = 20
}

variable "summarizer_fallback_off_alarm_period_seconds" {
  description = "Evaluation period in seconds for the fallback OFF alarm."
  type        = number
  default     = 60
}

variable "summarizer_fallback_off_alarm_evaluation_periods" {
  description = "Number of periods evaluated for the fallback OFF alarm."
  type        = number
  default     = 1
}

variable "summarizer_fallback_off_alarm_datapoints_to_alarm" {
  description = "Number of breaching periods required before the fallback OFF alarm enters ALARM."
  type        = number
  default     = 1
}
