output "cluster_name" {
  value = aws_ecs_cluster.staging.name
}

output "image_repository" {
  value = aws_ecr_repository.application.repository_url
}

output "component_repositories" {
  value = { for name, repo in aws_ecr_repository.component : name => repo.repository_url }
}

output "evidence_bucket" {
  value = aws_s3_bucket.evidence.id
}

output "private_subnets" {
  value = aws_subnet.private[*].id
}

output "database_enabled" {
  value = var.enable_database
}
output "runtime_task_definitions" {
  value = { for lane, task in aws_ecs_task_definition.runtime : lane => task.arn }
}
output "runtime_security_group" {
  value = aws_security_group.app.id
}
output "load_balancer_dns_name" {
  description = "Point your staging hostname (CNAME) here"
  value       = try(aws_lb.api[0].dns_name, null)
}
output "load_balancer_public" {
  value = local.public_ingress
}
output "service_names" {
  value = { for lane, service in aws_ecs_service.runtime : lane => service.name }
}
output "database_identifier" {
  value = try(aws_db_instance.staging[0].identifier, null)
}
output "database_host" {
  value = try(aws_db_instance.staging[0].address, null)
}
output "migration_log_group" {
  value = try(aws_cloudwatch_log_group.service["migration"].name, null)
}
output "lane_security_groups" {
  description = "Security groups each service lane joins, by name"
  value       = local.lane_security_groups
}
