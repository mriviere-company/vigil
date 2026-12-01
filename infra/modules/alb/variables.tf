variable "name_prefix" {
  type        = string
  description = "Prefix applied to every resource name/tag created by this module (e.g. \"vigil-dev\")."
}

variable "vpc_id" {
  type        = string
  description = "VPC ID the ALB and its target group live in."
}

variable "public_subnet_ids" {
  type        = list(string)
  description = "Public subnet IDs (one per AZ) the ALB is deployed into."
}

variable "alb_security_group_id" {
  type        = string
  description = "Security group ID attached to the ALB (from the network module)."
}

variable "certificate_arn" {
  type        = string
  description = "ARN of an ACM certificate (in the ALB's region) for the HTTPS listener. Empty (default) = HTTP only on port 80. When set: HTTPS on 443 forwards to the gateway and port 80 redirects (301) to HTTPS. Pair with the network module's enable_https so the ALB security group allows 443."
  default     = ""

  validation {
    condition     = var.certificate_arn == "" || can(regex("^arn:aws[a-z-]*:acm:", var.certificate_arn))
    error_message = "certificate_arn must be empty or an ACM certificate ARN (arn:aws:acm:<region>:<account>:certificate/<id>)."
  }
}

variable "ssl_policy" {
  type        = string
  description = "TLS security policy of the HTTPS listener (only used when certificate_arn is set)."
  default     = "ELBSecurityPolicy-TLS13-1-2-2021-06"
}

variable "target_port" {
  type        = number
  description = "Port the gateway container listens on; the target group forwards to this port."
  default     = 8080
}

variable "health_check_path" {
  type        = string
  description = "Path the target group health check requests (matches the gateway's GET /v1/health endpoint)."
  default     = "/v1/health"
}

variable "alarm_response_time_threshold_seconds" {
  type        = number
  description = "p95 TargetResponseTime threshold (seconds) above which the CloudWatch alarm fires. 0.2 = 200ms, the p95 latency target from PLAN.md §1/§3."
  default     = 0.2
}

variable "tags" {
  type        = map(string)
  description = "Common tags applied to every resource this module creates."
  default     = {}
}
