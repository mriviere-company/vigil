# Remote state: S3 for the state file, with Terraform's native S3 locking
# (`use_lockfile`, GA since 1.11) — a lock object in the same bucket, no
# second AWS resource to manage.
#
# PARTIAL backend configuration: the bucket and region are account-specific
# (S3 bucket names are global, so a literal here would point every fork at
# the original author's bucket), so they are NOT in this file. Terraform
# backend blocks cannot reference variables or locals, so they are supplied
# at init time instead:
#
#   scripts/bootstrap-backend.sh        # once per account: creates the
#                                       # bucket and writes backend.hcl
#   terraform init -backend-config=backend.hcl
#
# backend.hcl is git-ignored (see backend.hcl.example for its shape). CI
# passes the same two values as `-backend-config` flags (deploy.yml, from
# the TF_STATE_BUCKET repository variable). `key`, `use_lockfile` and
# `encrypt` are the same for everyone, so they stay literal here.
#
# History: this originally used the classic DynamoDB lock table
# (`dynamodb_table`), the long-standing standard setup. Terraform 1.15
# deprecates that parameter outright, which tipped the trade-off — migrated
# to the native lockfile on 2026-07-11, before any state was written
# (nothing to migrate). The DynamoDB variant remains a one-line swap if
# ever needed for older Terraform versions.
terraform {
  backend "s3" {
    # bucket and region: supplied via -backend-config (see above).
    key          = "dev/terraform.tfstate"
    use_lockfile = true
    encrypt      = true
  }
}
