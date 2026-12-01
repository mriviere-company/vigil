# Cost-guardrails root — PERSISTENT. This root is applied once and is
# deliberately excluded from the end-of-session `terraform destroy`
# ritual (PLAN.md §7 / CLAUDE.md): a budget that disappears with the dev
# stack protects nothing. Its state lives in the same bucket as dev's
# but under its own key, so the two roots cannot lock or clobber each
# other. Same partial-backend mechanics as environments/dev/backend.tf:
# bucket and region come from `terraform init -backend-config=backend.hcl`
# (git-ignored; copy backend.hcl.example or let
# scripts/bootstrap-backend.sh print it) — see that file's header for the
# full rationale.
terraform {
  backend "s3" {
    # bucket and region: supplied via -backend-config.
    key          = "guardrails/terraform.tfstate"
    use_lockfile = true
    encrypt      = true
  }
}
