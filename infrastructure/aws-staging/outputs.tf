output "cluster_name" {
  value = aws_ecs_cluster.staging.name
}

output "image_repository" {
  value = aws_ecr_repository.application.repository_url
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
