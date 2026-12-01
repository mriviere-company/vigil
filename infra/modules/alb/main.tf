# ALB module: public listener(s) -> gateway target group only. The two
# inference services are never reachable from the ALB (PLAN.md §2) — they
# sit behind Cloud Map / the gateway's security group instead (see the
# ecs-service module's enable_service_discovery option).
#
# HTTPS is optional and off by default: a certificate needs a domain you
# own, which a fork cannot be assumed to have. Without var.certificate_arn
# the ALB serves plain HTTP on 80 (documented limitation in infra/README.md,
# rather than worked around with a self-signed cert, which would just move
# the "not really secure" problem without adding anything real). With an
# ACM certificate ARN, 443 forwards to the gateway and 80 becomes a 301
# redirect to HTTPS.

locals {
  https_enabled = var.certificate_arn != ""

  # The listener that actually forwards traffic to the gateway: HTTPS when a
  # certificate is configured (port 80 then only redirects), else HTTP.
  # Guard rules (/metrics block) attach to this one.
  forwarding_listener_arn = local.https_enabled ? aws_lb_listener.https[0].arn : aws_lb_listener.http.arn
}

resource "aws_lb" "this" {
  name               = "${var.name_prefix}-alb"
  internal           = false
  load_balancer_type = "application"
  subnets            = var.public_subnet_ids
  security_groups    = [var.alb_security_group_id]

  # Dev environment gets destroyed at the end of every session (PLAN.md
  # §7 / infra/README.md) — deletion protection would turn that into a
  # two-step manual process, so it's left off here.
  enable_deletion_protection = false

  tags = merge(var.tags, {
    Name = "${var.name_prefix}-alb"
  })
}

resource "aws_lb_target_group" "gateway" {
  name        = "${var.name_prefix}-gateway-tg"
  port        = var.target_port
  protocol    = "HTTP"
  vpc_id      = var.vpc_id
  target_type = "ip" # required: Fargate awsvpc-mode tasks register by IP, not instance ID

  health_check {
    path                = var.health_check_path
    matcher             = "200"
    protocol            = "HTTP"
    interval            = 30
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }

  tags = merge(var.tags, {
    Name = "${var.name_prefix}-gateway-tg"
  })
}

# Port 80. Without a certificate this is a plain-HTTP forwarding listener —
# a documented, accepted limitation of the default (domain-less) setup
# (PLAN.md Phase 5: "HTTP documenté comme limitation"; see infra/README.md
# "Limitations"). Suppressed inline, next to the resource it excuses, rather
# than via a repo-wide .trivyignore. The suppression only matters in that
# default case: once var.certificate_arn is set, this listener is a 301
# redirect to HTTPS, which the check accepts on its own.
#trivy:ignore:AVD-AWS-0054
resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.this.arn
  port              = 80
  protocol          = "HTTP"

  # Default action = catch-all forward to the gateway (no certificate) or a
  # permanent redirect to HTTPS (certificate set). ALB evaluates listener
  # *rules* (below) before falling back to the default action regardless of
  # resource declaration order, so the /metrics block still applies first
  # for matching paths — see aws_lb_listener_rule.block_metrics.
  dynamic "default_action" {
    for_each = local.https_enabled ? [] : [1]
    content {
      type             = "forward"
      target_group_arn = aws_lb_target_group.gateway.arn
    }
  }

  dynamic "default_action" {
    for_each = local.https_enabled ? [1] : []
    content {
      type = "redirect"

      redirect {
        port        = "443"
        protocol    = "HTTPS"
        status_code = "HTTP_301"
      }
    }
  }
}

# Port 443, only when a certificate is supplied. TLS 1.3 policy with 1.2
# fallback (the AWS-recommended "modern" policy).
resource "aws_lb_listener" "https" {
  count = local.https_enabled ? 1 : 0

  load_balancer_arn = aws_lb.this.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = var.ssl_policy
  certificate_arn   = var.certificate_arn

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.gateway.arn
  }
}

# /metrics must never be reachable through the public ALB (PLAN.md §3:
# Prometheus /metrics is "non exposé publiquement via ALB") — matched and
# short-circuited with a fixed 403 ahead of the default forward action, on
# whichever listener forwards traffic (the HTTP one by default, the HTTPS
# one when a certificate is set; the HTTP listener then only redirects).
resource "aws_lb_listener_rule" "block_metrics" {
  listener_arn = local.forwarding_listener_arn
  priority     = 1 # low number = evaluated before the listener's default forward

  action {
    type = "fixed-response"

    fixed_response {
      content_type = "text/plain"
      message_body = "403 Forbidden"
      status_code  = "403"
    }
  }

  condition {
    path_pattern {
      values = ["/metrics*"]
    }
  }
}

# p95 latency alarm — no SNS topic/action wired up (kept out of scope per
# the brief; see infra/README.md). Still useful on its own: visible ALARM
# state in the CloudWatch console/API without needing to build a
# notification pipeline for a dev environment nobody's paging on.
resource "aws_cloudwatch_metric_alarm" "p95_latency" {
  alarm_name          = "${var.name_prefix}-alb-p95-latency"
  alarm_description   = "ALB p95 TargetResponseTime above ${var.alarm_response_time_threshold_seconds}s (PLAN.md p95 < 200ms target). SNS notification intentionally not wired up — see infra/README.md."
  namespace           = "AWS/ApplicationELB"
  metric_name         = "TargetResponseTime"
  extended_statistic  = "p95"
  period              = 60
  evaluation_periods  = 3
  comparison_operator = "GreaterThanThreshold"
  threshold           = var.alarm_response_time_threshold_seconds
  treat_missing_data  = "notBreaching"

  dimensions = {
    LoadBalancer = aws_lb.this.arn_suffix
  }

  alarm_actions = []
  ok_actions    = []

  tags = var.tags
}
