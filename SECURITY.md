# Security policy

vigil is a personal portfolio project, free to reuse under the MIT licence and provided as-is.

## Supported versions

Only the latest `main` and the latest published GHCR images (`ghcr.io/mriviere-company/vigil-*`) are supported.

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub's private vulnerability reporting: open the repository's **Security** tab and choose **Report a vulnerability**. Do not open a public issue or pull request for a security problem.

Responses are best-effort, with no SLA.

## Scope

In scope: gateway authentication and rate limiting, the inference services, the Dockerfiles and compose files, the Terraform code and the CI workflows.

Out of scope:

- The accuracy of the upstream models: moderation quality is not a security issue.
- Deployments that override the safe defaults, for example the local `dev-free` / `dev-pro` API keys exposed publicly.
