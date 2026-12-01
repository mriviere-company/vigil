output "alb_dns_name" {
  description = "Public DNS name of the ALB (the acceptance curl target: <url_scheme>://<this>)."
  value       = aws_lb.this.dns_name
}

output "alb_arn" {
  description = "ARN of the ALB."
  value       = aws_lb.this.arn
}

output "listener_arn" {
  description = "ARN of the listener that forwards traffic to the gateway (HTTPS when a certificate is set, else HTTP)."
  value       = local.forwarding_listener_arn
}

output "https_enabled" {
  description = "True when a certificate is configured (HTTPS on 443, port 80 redirects)."
  value       = local.https_enabled
}

output "url_scheme" {
  description = "URL scheme clients should use: \"https\" when a certificate is configured, else \"http\"."
  value       = local.https_enabled ? "https" : "http"
}

output "target_group_arn" {
  description = "ARN of the gateway target group — pass this into the gateway ecs-service module call's target_group_arn variable."
  value       = aws_lb_target_group.gateway.arn
}
