output "state_bucket" {
  value = aws_s3_bucket.state.id
}
output "deployer_role_arn" {
  description = "GitHub variable AWS_DEPLOY_ROLE_ARN (environment: staging)"
  value       = aws_iam_role.github["deployer"].arn
}
output "closer_role_arn" {
  description = "GitHub variable AWS_CLOSE_ROLE_ARN (environment: staging-close)"
  value       = aws_iam_role.github["closer"].arn
}
output "certificate_arn" {
  value = aws_acm_certificate_validation.staging.certificate_arn
}
output "dns_zone_id" {
  value = aws_route53_zone.staging.zone_id
}
output "name_servers" {
  description = "Add these as NS records for the staging name at your DNS provider, once"
  value       = aws_route53_zone.staging.name_servers
}
