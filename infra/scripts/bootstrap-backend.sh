#!/usr/bin/env bash
#
# One-time (idempotent) setup of the Terraform remote state backend:
# an S3 bucket for state files. State locking uses Terraform's native S3
# lockfile (`use_lockfile` in backend.tf) — no DynamoDB table needed (the
# classic `dynamodb_table` setup was migrated away 2026-07-11 after
# Terraform 1.15 deprecated the parameter).
# Run this ONCE per AWS account, before the first `terraform init` in
# infra/environments/dev/ (or guardrails/). Re-running it is safe: every
# step checks whether its resource already exists before creating it, and
# an existing backend.hcl is never overwritten.
#
# The bucket name is derived from the account ID of the credentials in use
# (S3 bucket names are global, so a fixed name would collide between
# forks): vigil-tfstate-<account_id>-<region>. Override with env vars:
#   TF_STATE_BUCKET   full bucket name (e.g. to keep an existing bucket)
#   AWS_REGION        bucket region (default ca-central-1)
#
# The environments use a *partial* backend configuration (backend.tf has no
# bucket/region): this script writes backend.hcl next to each backend.tf
# (git-ignored) and prints the `terraform init -backend-config=backend.hcl`
# command to run.
#
# Requires: aws cli v2, configured credentials with permission to create
# S3 buckets.

set -euo pipefail

REGION="${AWS_REGION:-ca-central-1}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_DIRS=("$SCRIPT_DIR/../environments/dev" "$SCRIPT_DIR/../environments/guardrails")

log() {
  printf '[bootstrap-backend] %s\n' "$1"
}

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "error: '$1' is required but not found on PATH" >&2
    exit 1
  fi
}

require_cmd aws

if [ -n "${TF_STATE_BUCKET:-}" ]; then
  BUCKET="$TF_STATE_BUCKET"
else
  ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
  BUCKET="vigil-tfstate-${ACCOUNT_ID}-${REGION}"
fi

log "bucket=${BUCKET} region=${REGION}"

# --- S3 state bucket -------------------------------------------------

if aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  log "S3 bucket ${BUCKET} already exists — skipping creation"
else
  log "creating S3 bucket ${BUCKET}"
  # head-bucket also fails when the name is taken by ANOTHER account, in
  # which case create-bucket fails too: say so instead of a bare AWS error.
  if [ "$REGION" = "us-east-1" ]; then
    # us-east-1 is the one region that rejects an explicit
    # LocationConstraint matching itself.
    create_cmd=(aws s3api create-bucket --bucket "$BUCKET" --region "$REGION")
  else
    create_cmd=(aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" \
      --create-bucket-configuration "LocationConstraint=${REGION}")
  fi
  if ! "${create_cmd[@]}"; then
    echo "error: could not create or access bucket ${BUCKET} (S3 names are global:" >&2
    echo "       it may belong to another account — set TF_STATE_BUCKET to another name)" >&2
    exit 1
  fi
fi

log "ensuring versioning is enabled (state history / recovery from a bad apply)"
aws s3api put-bucket-versioning \
  --bucket "$BUCKET" \
  --versioning-configuration Status=Enabled

log "ensuring default encryption (SSE-S3/AES256) is set"
aws s3api put-bucket-encryption \
  --bucket "$BUCKET" \
  --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'

log "ensuring public access is fully blocked (state may contain sensitive values)"
aws s3api put-public-access-block \
  --bucket "$BUCKET" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true

# --- backend.hcl -------------------------------------------------------------

BACKEND_HCL="bucket = \"${BUCKET}\"
region = \"${REGION}\""

for dir in "${ENV_DIRS[@]}"; do
  target="$dir/backend.hcl"
  if [ -e "$target" ]; then
    log "environments/$(basename "$dir")/backend.hcl already exists — left untouched"
  else
    printf '%s\n' "$BACKEND_HCL" >"$target"
    log "wrote environments/$(basename "$dir")/backend.hcl (git-ignored)"
  fi
done

log "done — backend ready. backend.hcl content:"
printf '%s\n' "$BACKEND_HCL"
log "next, from infra/environments/dev (or guardrails):"
log "  terraform init -backend-config=backend.hcl"
