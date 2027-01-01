output "vpc_id" {
  description = "ID of the dev VPC."
  value       = aws_vpc.main.id
}

output "public_subnet_id" {
  description = "ID of the public subnet."
  value       = aws_subnet.public.id
}

output "security_group_id" {
  description = "ID of the dev server security group."
  value       = aws_security_group.dev_server.id
}

output "instance_id" {
  description = "ID of the dev server instance."
  value       = aws_instance.dev_server.id
}

output "instance_id_parameter_name" {
  description = "Name of the SSM parameter that holds the dev server instance ID."
  value       = aws_ssm_parameter.instance_id.name
}

output "ami_id" {
  description = "AMI the dev server was launched from."
  value       = nonsensitive(aws_instance.dev_server.ami)
}

output "url" {
  description = "Address the dev server is served on, through CloudFront."
  value       = "https://${local.fqdn}"
}

output "cloudfront_domain_name" {
  description = "Domain name of the CloudFront distribution the Route 53 alias points at."
  value       = aws_cloudfront_distribution.dev.domain_name
}

output "cloudfront_distribution_id" {
  description = "ID of the CloudFront distribution."
  value       = aws_cloudfront_distribution.dev.id
}

output "cloudfront_distribution_id_parameter_name" {
  description = "Name of the SSM parameter that holds the CloudFront distribution ID."
  value       = aws_ssm_parameter.cloudfront_distribution_id.name
}

output "frontend_bucket_name" {
  description = "Name of the S3 bucket that holds the frontend static build."
  value       = aws_s3_bucket.frontend.bucket
}

output "frontend_bucket_parameter_name" {
  description = "Name of the SSM parameter that holds the frontend S3 bucket name."
  value       = aws_ssm_parameter.frontend_bucket.name
}

output "iam_role_name" {
  description = "IAM role attached to the dev server."
  value       = aws_iam_role.dev_server.name
}

output "instance_profile_name" {
  description = "IAM instance profile attached to the dev server."
  value       = aws_iam_instance_profile.dev_server.name
}

output "ssm_start_session_command" {
  description = "Command to open a shell on the dev server via SSM Session Manager."
  value       = "aws ssm start-session --region ${var.region} --target ${aws_instance.dev_server.id}"
}

output "dev_operator_user_name" {
  description = "IAM user for opening SSM sessions on the dev server."
  value       = aws_iam_user.dev_operator.name
}

output "news_queue_url" {
  description = "URL of the queue the crawler sends articles to."
  value       = aws_sqs_queue.news.url
}

output "news_dlq_url" {
  description = "URL of the news queue's dead-letter queue, which also receives over-length articles from the crawler."
  value       = aws_sqs_queue.news_dlq.url
}

output "news_summarized_dlq_url" {
  description = "URL of the summarized queue's dead-letter queue."
  value       = aws_sqs_queue.news_summarized_dlq.url
}

output "news_summarized_dlq_arn" {
  description = "ARN of the summarized queue's dead-letter queue."
  value       = aws_sqs_queue.news_summarized_dlq.arn
}

output "incident_io_sns_topic_arn" {
  description = "ARN of the SNS topic every pipeline alarm notifies, which forwards to incident.io."
  value       = aws_sns_topic.incident_io.arn
}

output "news_summarized_queue_url" {
  description = "URL of the queue the poller sends summary results to."
  value       = aws_sqs_queue.news_summarized.url
}

output "crawler_function_name" {
  description = "Name of the crawler Lambda function."
  value       = aws_lambda_function.crawler.function_name
}

output "crawler_pending_table_name" {
  description = "DynamoDB table of crawler messages whose send failed, waiting for the next run."
  value       = aws_dynamodb_table.crawler_pending.name
}

output "crawler_seen_table_name" {
  description = "DynamoDB table of articles the crawler has already sent."
  value       = aws_dynamodb_table.crawler_seen.name
}

output "crawler_dashboard_name" {
  description = "CloudWatch dashboard for hourly crawler counts and daily collection totals."
  value       = aws_cloudwatch_dashboard.crawler.dashboard_name
}

output "poller_user_name" {
  description = "IAM user whose access key the poller uses to consume the news queue and send results, and Fluent Bit beside it to ship their logs."
  value       = aws_iam_user.poller.name
}

output "app_log_group_name" {
  description = "CloudWatch Logs group the dev server's containers write to through the awslogs driver."
  value       = aws_cloudwatch_log_group.app.name
}

output "poller_log_group_name" {
  description = "CloudWatch Logs group Fluent Bit on the GPU host ships the poller's JSON logs to."
  value       = aws_cloudwatch_log_group.poller.name
}

output "llm_log_group_name" {
  description = "CloudWatch Logs group Fluent Bit on the GPU host ships the model server's logs to."
  value       = aws_cloudwatch_log_group.llm.name
}

output "app_log_dashboard_name" {
  description = "CloudWatch dashboard that shows the container logs, one table per container."
  value       = aws_cloudwatch_dashboard.app_logs.dashboard_name
}

output "news_store_function_name" {
  description = "Lambda that posts each summarized article to the backend's internal API."
  value       = aws_lambda_function.news_store.function_name
}

output "news_store_mapping_uuid" {
  description = "UUID of the news store's SQS event source mapping, for aws lambda update-event-source-mapping --uuid."
  value       = aws_lambda_event_source_mapping.news_store.uuid
}

output "internal_api_token_parameter" {
  description = "SSM SecureString holding the internal API token. Terraform creates it with a placeholder; write the real value with aws ssm put-parameter --overwrite."
  value       = aws_ssm_parameter.internal_api_token.name
}

output "summary_archive_bucket_name" {
  description = "S3 bucket holding archived summary results, legacy DB exports, and Athena query results."
  value       = aws_s3_bucket.summary_archive.bucket
}

output "summary_archive_glue_database_name" {
  description = "Glue Data Catalog database for querying archived summary results."
  value       = aws_glue_catalog_database.summary_archive.name
}

output "summary_archive_athena_workgroup_name" {
  description = "Athena workgroup configured with the summary archive query result location."
  value       = aws_athena_workgroup.summary_archive.name
}

output "summarizer_function_name" {
  description = "Name of the OpenRouter summarizer Lambda function."
  value       = aws_lambda_function.summarizer.function_name
}

output "summarizer_fallback_mapping_uuid" {
  description = "UUID of the summarizer Lambda's main-queue fallback SQS event source mapping."
  value       = aws_lambda_event_source_mapping.summarizer_fallback.uuid
}

output "openrouter_api_key_parameter" {
  description = "SSM SecureString holding the OpenRouter API key. Terraform creates it with a placeholder; write the real value with put-openrouter-api-key.sh."
  value       = aws_ssm_parameter.openrouter_api_key.name
}

output "summarizer_fallback_on_alarm_name" {
  description = "CloudWatch alarm name that enables the main-queue fallback event source mapping."
  value       = aws_cloudwatch_metric_alarm.summarizer_fallback_on.alarm_name
}

output "summarizer_fallback_off_alarm_name" {
  description = "CloudWatch alarm name that disables the main-queue fallback event source mapping."
  value       = aws_cloudwatch_metric_alarm.summarizer_fallback_off.alarm_name
}

output "summarizer_fallback_toggle_function_name" {
  description = "Name of the Lambda function that toggles the main-queue fallback event source mapping on alarm changes."
  value       = aws_lambda_function.summarizer_fallback_toggle.function_name
}
