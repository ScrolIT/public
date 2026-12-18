output "oidc_provider_arn" {
  description = "ARN of the GitHub Actions OIDC provider in use."
  value       = local.oidc_provider_arn
}

output "app_deploy_role_arn" {
  description = "Value for the AWS_ROLE_ARN secret in the app repository."
  value       = aws_iam_role.app_deploy.arn
}

output "app_deploy_allowed_subjects" {
  description = "OIDC subject patterns allowed to assume the app deploy role."
  value       = local.app_allowed_subjects
}

output "ecr_repository_name" {
  description = "Name of the dev ECR repository."
  value       = aws_ecr_repository.dev.name
}

output "ecr_repository_url" {
  description = "URL of the dev ECR repository, used as the image name prefix."
  value       = aws_ecr_repository.dev.repository_url
}

output "crawler_ecr_repository_url" {
  description = "URL of the crawler Lambda's ECR repository, used as the image name prefix."
  value       = aws_ecr_repository.crawler.repository_url
}

output "summarizer_ecr_repository_url" {
  description = "URL of the summarizer Lambda's ECR repository, used as the image name prefix."
  value       = aws_ecr_repository.summarizer.repository_url
}

output "ecr_login_command" {
  description = "Command to log docker in to the dev ECR registry."
  value       = "aws ecr get-login-password --region ${var.region} | docker login --username AWS --password-stdin ${aws_ecr_repository.dev.registry_id}.dkr.ecr.${var.region}.amazonaws.com"
}

output "hosted_zone_id" {
  description = "ID of the Route 53 hosted zone for the project domain."
  value       = aws_route53_zone.main.zone_id
}

output "name_servers" {
  description = "Name servers of the hosted zone. Enter these four at gabia as the domain's name servers."
  value       = aws_route53_zone.main.name_servers
}

output "dev_instance_power_role_arn" {
  description = "ARN of the role that stops and starts the dev instance."
  value       = aws_iam_role.dev_instance_power.arn
}
