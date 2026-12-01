output "alb_url" {
  description = "Base URL of the ALB (http, or https when certificate_arn is set) — the acceptance target: curl this after apply (e.g. curl -H \"X-API-Key: dev-free\" <this>/v1/health). With HTTPS, browse/curl your own domain (CNAME to alb_dns_name) instead: the certificate does not match the ALB's own hostname."
  value       = "${module.alb.url_scheme}://${module.alb.alb_dns_name}"
}

output "ecr_repository_urls" {
  description = "Map of service name -> ECR repository URL. Use with `aws ecr get-login-password` + `docker push` before the first apply (see infra/README.md)."
  value       = module.ecr.repository_urls
}

output "cluster_name" {
  description = "ECS cluster name."
  value       = aws_ecs_cluster.this.name
}

output "alb_dns_name" {
  description = "Public DNS name of the ALB — point a CNAME (your domain, the one the ACM certificate was issued for) at this when using HTTPS."
  value       = module.alb.alb_dns_name
}
