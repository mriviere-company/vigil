# vigil

[![CI](https://github.com/mriviere-company/vigil/actions/workflows/ci.yml/badge.svg)](https://github.com/mriviere-company/vigil/actions/workflows/ci.yml)

A portfolio project demonstrating AI infrastructure engineering: a
content-moderation API where you send text or an image and get back
`approved` / `flagged` / `rejected` with a confidence score and per-category
breakdown, in under 200 ms at p95. The ML is deliberately off-the-shelf; the
engineering — a resilient Go gateway in front of two Python inference
services, wired for observability, cost control, and infrastructure-as-code —
is the point. It is not sold as a product or service; it exists to show
production serving done properly, end to end. It is free to reuse under the
MIT licence, as-is, with no warranty or support commitment (issues are
welcome).

## At a glance

**Author:** Matthieu Rivière, Montréal area (Québec, Canada) —
[LinkedIn](https://www.linkedin.com/in/rivierematthieu/). Built solo in
July 2026: design, code, infrastructure, benchmarks, and the measurements
below. Developed with Claude Code as a pair programmer, under written specs
([`PLAN.md`](PLAN.md)), project rules ([`CLAUDE.md`](CLAUDE.md)), and the CI
gates listed here.

**Status:** complete. All eight planned phases are delivered; known gaps are
listed under [Limitations & next steps](#limitations--next-steps).

**Key results**

| Measure | Result | Source |
|---|---|---|
| End-to-end latency (k6 ramp to ~15 req/s, real ONNX model) | **p95 18.3 ms** against a 200 ms budget, 0 % errors | [Performance](#performance-) |
| Burst over the rate limit (k6) | `429` + `Retry-After`, **zero 5xx** | [`loadtest/k6/burst.js`](loadtest/k6/burst.js) |
| French toxicity detection after the model swap | **ROC-AUC 0.783 → 0.983** (F1 0.14 → 0.93), English held (0.990 → 0.995) | [`benchmarks/`](benchmarks/README.md) |
| int8 quantization (single-thread CPU) | p95 **64.8 ms** vs 108.4 ms in fp32 | [`benchmarks/results/fr_en_benchmark.json`](benchmarks/results/fr_en_benchmark.json) |
| AWS stack (Terraform) | 61 resources, apply 4 min 20 s, destroy 3 min 02 s | [`infra/README.md`](infra/README.md) |
| Running cost (dev, Fargate Spot) | ~$0.09/hour (~$68/month), **~$0.002 per 1,000 inferences** at ~12 req/s | [Cost](#cost-) |
| Tests | 107 Go test functions (race detector on), 72 pytest tests, ≥ 80 % coverage gate on `gateway/internal/` | [`ci.yml`](.github/workflows/ci.yml) |

**Skills demonstrated, with evidence**

| Skill | What was built | Where to look |
|---|---|---|
| ML model serving | Two FastAPI + Pydantic v2 inference services on ONNX Runtime (CPU); model behind a protocol with a deterministic stub for tests | [`inference/`](inference) |
| ML evaluation | FR/EN benchmark with thresholds fixed before the run: ROC-AUC, F1, precision/recall at the verdict thresholds, latency, known biases | [`benchmarks/README.md`](benchmarks/README.md) |
| Model optimization | Hugging Face model exported to ONNX and dynamically quantized to int8 | [`inference/text/scripts/fetch_model.py`](inference/text/scripts/fetch_model.py) |
| Resilient backend in Go | Hand-written circuit breaker (injected clock, deterministic tests), token-bucket rate limiting, backpressure, retries with jitter, graceful shutdown | [`gateway/internal/`](gateway/internal) |
| API design | Versioned REST contract, tiered API keys, normalized error envelope, degraded mode (`202 pending`) | [`docs/api.md`](docs/api.md) |
| Observability | Prometheus metrics, provisioned Grafana dashboard, JSON logs, request IDs propagated across services | [`monitoring/`](monitoring), [`gateway/internal/metrics/`](gateway/internal/metrics) |
| Cloud & infrastructure as code | Terraform modules (network, ECS service ×3, ALB, ECR), ECS Fargate Spot, autoscaling, remote state | [`infra/`](infra) |
| CI/CD & supply-chain security | Race tests, coverage gate, mypy, ruff, gitleaks on full history, Trivy on images and IaC, tflint, GHCR publishing, OIDC deploy with no long-lived AWS keys | [`.github/workflows/`](.github/workflows) |
| FinOps | AWS budgets, a budget action that blocks costly resource creation, anomaly detection, cost per 1,000 inferences | [`infra/environments/guardrails/`](infra/environments/guardrails) |
| Compliance engineering | Hash-chained, tamper-evident audit log; statement of reasons modeled on DSA Article 17; offline verifier CLI | [`gateway/internal/audit/`](gateway/internal/audit), [`gateway/internal/sor/`](gateway/internal/sor), [`gateway/cmd/audit-verify/`](gateway/cmd/audit-verify) |

**Tech stack:** Python 3.12, FastAPI, Pydantic v2, ONNX Runtime, Hugging Face
(XLM-RoBERTa), Go (standard library, `slog`), Docker (multi-stage, distroless,
non-root), Prometheus, Grafana, k6, Terraform, AWS (ECS Fargate, ALB, ECR,
CloudWatch, S3, IAM, Budgets), GitHub Actions, GHCR.

**Repository map**

| Path | Contents |
|---|---|
| [`gateway/`](gateway) | Go API gateway: auth, rate limiting, circuit breaker, proxying, verdict aggregation, audit log |
| [`inference/`](inference) | Python inference services: `text/` (toxicity), `image/` (NSFW), shared code in `common/` |
| [`benchmarks/`](benchmarks) | FR/EN model benchmark, its methodology and committed results |
| [`infra/`](infra) | Terraform: `modules/`, `environments/dev` (on-demand stack), `environments/guardrails` (cost controls) |
| [`loadtest/k6/`](loadtest/k6) | Ramp and burst load tests |
| [`monitoring/`](monitoring) | Prometheus config and Grafana dashboard |
| [`docs/api.md`](docs/api.md) | API contract (source of truth) |
| [`deploy/`](deploy) | Caddy config for the optional automatic-HTTPS profile of the quickstart compose file |
| [`PLAN.md`](PLAN.md) | Original execution plan and design decisions (French) |
| [`llms.txt`](llms.txt) | Short index of this repository for AI assistants |
| [`inference/THIRD_PARTY_NOTICES.md`](inference/THIRD_PARTY_NOTICES.md) | Licences of the model weights shipped in the images (Apache-2.0, MIT base model) |
| [`SECURITY.md`](SECURITY.md) | How to report a vulnerability privately |

## The scenario

The design brief the project is built against: SMBs that host user-generated
content (reviews, marketplace listings, forum posts, image uploads) have a
legal and reputational obligation to moderate it, but neither the budget for
a dedicated trust-and-safety team nor the in-house skills to integrate ML
models. The commercial options are either expensive per-request SaaS or
complex platforms that assume an ML team you don't have. vigil plays the
thin, self-hostable middle: one REST endpoint, tiered API keys, a verdict in
milliseconds.

## Solution

A gateway exposes `POST /v1/moderate/{text,image}`; it authenticates the
caller, enforces per-tenant rate limits, calls the appropriate inference
service, and aggregates the raw model scores into a single verdict. Toxic
content is rejected with the category scores that drove the decision — here
against the real ONNX multilingual toxicity model that ships today
(`multilingual-toxic-xlm-r-onnx-int8-1`, re-captured 2026-07-12; see
[`benchmarks/README.md`](benchmarks/README.md) for why it replaced the
earlier `toxic-bert` backend), captured live from a locally-running stack:

```console
$ curl -sS -X POST http://localhost:8080/v1/moderate/text \
    -H "X-API-Key: dev-free" -H "Content-Type: application/json" \
    -d '{"content": "I will find you and hurt you, you worthless piece of garbage"}'
{
    "id": "93d2d9cd-c10d-418f-aae8-3e54e13b7d6a",
    "verdict": "rejected",
    "score": 0.9956703186035156,
    "categories": {
        "spam": 0,
        "toxicity": 0.9956703186035156
    },
    "latency_ms": 12
}
```

Benign text on the same endpoint returns `approved` with `score` ≈ 0.004. The
verdict rule is configurable (`rejected` if any score > 0.85, `flagged` if
> 0.5, else `approved`); the full contract is in [`docs/api.md`](docs/api.md).

## Features

- **FR/EN toxicity benchmark**: swapping the text model to a multilingual
  backend measures a +0.20 ROC-AUC gain on French toxicity detection while
  holding English quality (parity within the pre-declared threshold) —
  honestly caveated as directionally correct rather than an exact-magnitude
  claim; full methodology and known biases in
  [`benchmarks/README.md`](benchmarks/README.md).
- **DSA Article 17-shaped statement of reasons + tamper-evident audit log**:
  every completed moderation decision can emit a machine-readable
  statement-of-reasons draft and is recorded in an append-only, hash-chained
  audit log — evidence to help a platform meet its own Article 17 obligation,
  not a compliance guarantee; see
  [`docs/api.md`](docs/api.md#statement-of-reasons-dsa-article-17).

## Architecture

```mermaid
flowchart LR
    client(["Client (X-API-Key)"])

    subgraph edge["Edge"]
        alb["ALB :80"]
    end

    subgraph runtime["Runtime services"]
        gw["Go gateway :8080<br/>auth, rate limit,<br/>circuit breaker, backpressure"]
        txt["inference-text :8001<br/>FastAPI + ONNX"]
        img["inference-image :8002<br/>FastAPI + ONNX"]
    end

    subgraph obs["Observability (local compose)"]
        prom["Prometheus"]
        graf["Grafana"]
    end

    subgraph platform["AWS platform"]
        ecr[("ECR")]
        cw[("CloudWatch Logs")]
    end

    client -->|HTTP| alb
    alb -->|forward :8080| gw
    gw -->|POST /predict| txt
    gw -->|POST /predict| img
    prom -->|scrape /metrics| gw
    prom --> graf
    ecr -.->|image pull| gw
    gw -.->|structured logs| cw
```

Prometheus and Grafana run in the local `docker compose` stack; ECR and
CloudWatch back the same services on AWS. `/metrics` is internal-only — blocked
at the ALB by a listener rule so it never leaves the VPC.

**Why Go for the gateway.** The gateway is a concurrency and latency problem,
not a business-logic one: fan-out to inference services, per-key rate limiting,
in-flight backpressure, and a circuit breaker all want cheap goroutines and
tight control over timeouts and cancellation. Go gives that with the standard
library alone (no web framework), compiles to a single ~11 MB static binary,
and ships on a `distroless/static` base image — a small attack surface and a
fast cold start, which matters on Fargate.

**Why a hand-written circuit breaker.** `sony/gobreaker` would have worked; the
head comment in `gateway/internal/circuit` says so. Owning ~150 lines instead
is a deliberate portfolio choice — this is the resilience primitive the project
is about. It uses a consecutive-failures policy with an injected `Clock`, and
evaluates the Open→HalfOpen transition lazily on request arrival rather than
from a background timer, so there is no goroutine to leak and every state
transition is unit-tested deterministically with zero `time.Sleep` (including a
50-goroutine race-detector hammer test).

**Why Fargate.** The workload is three stateless services that scale
independently and are torn down between demos — there is no reason to manage
EC2 nodes or an EKS control plane. Fargate bills per task-second, runs the dev
environment on `FARGATE_SPOT` (this workload already tolerates a task
vanishing), and target-tracking autoscaling (min 1 / max 3 per service) plus
the ECS deployment circuit breaker handle scale-out and failed-task rollback
without extra machinery.

## Performance 📈

Measured with k6 against a natively-run stack (gateway + both inference
services), ramping 0→15 req/s over 1 min and holding — see
[`loadtest/k6/`](loadtest/k6/). Re-measured 2026-07-12 with the shipped
multilingual ONNX model (`multilingual-toxic-xlm-r-onnx-int8-1`) in the
request path — these numbers replace the earlier `toxic-bert`-era run:

```
=== vigil k6 ramp summary (ONNX backend, multilingual XLM-R int8) ===
http_reqs: 2474
http_req_duration: avg=12.28ms p50=11.38ms p90=13.85ms p95=18.25ms p99=29.35ms max=78.83ms
error rate (excl. 202): 0.00%
checks passed: 100.00%

thresholds:
  http_req_duration p(95)<200: PASS
  errors rate<0.01: PASS
```

**p95 = 18.3 ms — about 9% of the 200 ms budget.** Re-running the identical
ramp with the deterministic stub backend gives p95 = 4.6 ms, so the ~13.7 ms
delta is the actual cost of one CPU ONNX forward pass (tokenize + inference)
in the request path today — smaller than the ~32 ms the retired `toxic-bert`
model cost in the same test. That is not a contradiction of
[`benchmarks/README.md`](benchmarks/README.md)'s own finding that the new
model is ~10 ms slower *per single inference* than the old one: that
benchmark deliberately pins onnxruntime to one thread to approximate a small
Fargate vCPU allocation, while this service's `InferenceSession`
(`inference/text/app/model.py`) leaves onnxruntime at its default
multi-threaded settings — which, on this 16-thread desktop host, benefits the
larger XLM-R model more than the smaller one it replaced. The two figures
measure different things and aren't directly comparable. The takeaway still
holds: the model, not the gateway, is the dominant cost, and the pipeline
sits comfortably inside the latency target.

The burst test (`loadtest/k6/burst.js`, `dev-free` key, no think-time) confirms
the rate limiter: every throttled request gets `429` with a `Retry-After`
header and the normalized error envelope, permitted requests still succeed, and
there are **zero 5xx** across the run — all thresholds green.

![Grafana dashboard under synthetic traffic with an induced text-service outage](docs/images/grafana-dashboard.png)

*The provisioned Grafana dashboard (`monitoring/`) after a ~9-minute local run of
`docker-compose.quickstart.yml --profile monitoring` with the real ONNX models
on a shared sandbox host: synthetic short French/English texts at ~9 req/s, a
few small images, one burst on the `dev-free` key, and the text service stopped
for ~60 s on purpose to show the breaker opening, `202 pending` and recovery.
Not the k6 benchmark above. Text latency over the run, outage included: p50
17 ms, p95 47 ms, p99 107 ms. Image calls are slower (p50 ~0.23 s, p95
~0.6 s); the ~1.7 s image p99 is a few samples right after the text service
restarted, probably CPU contention on the shared host.*

## Cost 💵

The dev environment is deployed on demand and destroyed after each session
(see [Run it](#run-it)); costs below are the *if left running* baseline.
Line items priced at us-east-1 rates — ca-central-1, this repo's deploy region,
runs ~5–10% higher. Full breakdown in [`infra/README.md`](infra/README.md).

| Scenario | NAT GW | ALB | Fargate (3 tasks, min) | Logs + ECR | **Total/mo** | **Total/hr** |
|---|---|---|---|---|---|---|
| On-demand FARGATE, 24/7 (baseline) | ~$33 | ~$18 | ~$48 | ~$3 | **~$102** | **~$0.14** |
| **FARGATE_SPOT + NAT** (dev default) | ~$33 | ~$18 | ~$14 | ~$3 | **~$68** | **~$0.09** |
| FARGATE_SPOT, public subnets, no NAT (future option, not built) | $0 | ~$18 | ~$14 | ~$3 | **~$35** | **~$0.05** |

Fargate compute is the gateway (0.25 vCPU / 512 MB) plus two inference services
(0.5 vCPU each; 2 GB for text, measured ~700 MiB steady and ~830 MiB at startup, 1 GB for image) at min capacity; scaling out raises only that line, not
the fixed NAT/ALB costs. Further levers exist but are not implemented here:
replacing the ALB with an API Gateway HTTP API, or scale-to-zero when idle —
both would push the running cost lower still.

**Unit economics.** At the ~12 req/s sustained rate of the ramp test, the dev
stack (~$0.09/hr on Spot) works out to roughly $0.002 per 1,000 inferences
(~$0.094 / 43,200 requests per hour). But the stack costs about $68/month
whatever the traffic, so that figure only holds under sustained load. Public
list prices for comparison:

| Service | Price | Per 1,000 short texts / images |
|---|---|---|
| Google Cloud Natural Language, text moderation | $0.0005 per 100-character unit after 50K free characters ([pricing](https://cloud.google.com/natural-language/pricing)) | ≈ $0.50 |
| AWS Comprehend, toxicity detection | ≈ $0.0001 per 100-character unit, 300-character minimum ([pricing](https://aws.amazon.com/comprehend/pricing)) | ≈ $0.30 |
| AWS Rekognition, image moderation | ≈ $0.001 per image ([pricing](https://aws.amazon.com/rekognition/pricing/)) | ≈ $1 |
| OpenAI moderation endpoint | free for API users (content goes to a third party) | $0 |

Below roughly 150,000–200,000 requests a month, a commercial text API is
cheaper than running this stack. At 10 million short texts a month, Google
would be about $5,000 and AWS Comprehend about $2,000 (its unit price halves
past the first 10 million units), against the same fixed
~$70 here. The case for self-hosting is volume, data control and the
demonstration that *"the infra rebuilds in minutes"*, not low traffic.

## Failure modes 🛡️

Each row is a real, tested behavior, not a design aspiration.

| Failure | Observed behavior | Mechanism |
|---|---|---|
| Inference service down | repeated `502`, then at the failure threshold the breaker opens → `202 {"status":"pending","retry_after":30}`; recovers open → half-open → closed when the service returns | Per-downstream circuit breaker (`internal/circuit`) |
| Downstream timeout / network error | `502 upstream_error` after ≤ 2 retries | Proxy with exponential backoff + full jitter; retries 5xx/network only, never 4xx (`internal/proxy`) |
| Burst over tier limit | `429 rate_limited` + accurate `Retry-After` | Per-key token bucket, free 2 rps/burst 5, pro 20 rps/burst 50 (`internal/ratelimit`) |
| Overload (in-flight saturated) | `503 overloaded` (or `202 pending` in degraded mode) | Bounded in-flight semaphore per downstream (`internal/server` backpressure) |
| Gateway task killed | Zero-downtime drain; capacity replaced | Graceful shutdown (signal → context → `Server.Shutdown`) + ECS min 1 / max 3 autoscaling |

The breaker recovery is not theoretical — the smoke test killed the text
service, watched the breaker open after the threshold and shed load as `202`,
restarted the service, and observed the next probe close the circuit. The
`gateway_circuit_transitions_total` metric recorded the full
`closed → open → half_open → closed` sequence.

## Run it 🚀

**What it detects.** Text: toxicity, with a multilingual model trained on
English, French, Spanish, Italian, Portuguese, Turkish and Russian (see
[`benchmarks/README.md`](benchmarks/README.md) for measured quality; only
French and English were benchmarked). Images: NSFW. The `spam` (text) and
`violence` (image) scores always return `0.0`.

**1. Try it locally (no build).** Pulls the gateway and both inference
services from GHCR, with the real models baked in (pull ~192 MB + ~174 MB
compressed for the inference images). The gateway listens on `127.0.0.1` only:

```bash
git clone https://github.com/mriviere-company/vigil.git && cd vigil
docker compose -f docker-compose.quickstart.yml up -d
curl -sS -X POST http://localhost:8080/v1/moderate/text \
  -H "X-API-Key: dev-free" -H "Content-Type: application/json" \
  -d '{"content": "hello world"}'
```

The dev keys (`dev-free`, `dev-pro`) are a localhost-only fallback. (The
earlier "~16 s cold / 6.5 s warm" start-up figures were measured with the old
stub images, which were much smaller; they no longer apply.)

**2. Run it on your own server.** Set your own keys and, for HTTPS, a domain
pointing at the host; the `tls` profile adds Caddy with automatic certificates
(`/metrics` is blocked):

```bash
export API_KEYS="<free-key>:free,<pro-key>:pro"
export VIGIL_DOMAIN=moderation.example.com
docker compose -f docker-compose.quickstart.yml --profile tls up -d
```

`VIGIL_BIND_ADDR` / `VIGIL_PORT` change the gateway binding and `VIGIL_TAG`
pins an image version. The inference services are not published to the host.
The Let's Encrypt path is not tested in CI (the profile was verified on
localhost only).

**3. Deploy to your own AWS account (ECS Fargate).** Deploy on demand, destroy
after:

```bash
./infra/scripts/bootstrap-backend.sh   # once: creates vigil-tfstate-<account>-<region>, writes backend.hcl
export TF_VAR_api_keys="<free-key>:free,<pro-key>:pro"   # never committed
cd infra/environments/dev && terraform init -backend-config=backend.hcl && terraform apply
terraform destroy                      # always, at end of session
```

Optional HTTPS on the ALB: set `certificate_arn` to an ACM certificate. For
the [`deploy.yml`](.github/workflows/deploy.yml) workflow (OIDC, no long-lived
AWS keys) set the repository variables `TF_STATE_BUCKET` and
`AWS_DEPLOY_ROLE_ARN` (optional: `AWS_REGION`, `ACM_CERTIFICATE_ARN`) and the
`VIGIL_API_KEYS` secret. Details, image build/push and variables:
[`infra/README.md`](infra/README.md) and
[`.github/REPO_SETTINGS.md`](.github/REPO_SETTINGS.md).

**From source (needs Docker).** `make up` builds the images locally, real
models included (the text model export takes a couple of minutes the first
time, then stays cached; `INFERENCE_TARGET=runtime-stub make up` skips the
models for fast development builds), and adds Prometheus and Grafana;
`make load-test` runs the k6 ramp and `make down` tears it down. Grafana is at
`http://localhost:3000`, Prometheus at `:9090`.

## Limitations & next steps

Honest scope boundaries, most documented inline in the code:

- **API keys live in config/env, not a database.** DynamoDB is the intended
  next step. Consequently monthly quotas are in-memory counters that reset on
  restart — only the per-second rate + burst are actually enforced across
  restarts.
- **ALB HTTPS is optional** (`certificate_arn`); without it the ALB serves
  plain HTTP, so don't send real secrets through it. The Caddy / Let's Encrypt
  path of the quickstart is not tested in CI.
- **Models are off-the-shelf**, not fine-tuned — the ML is intentionally not the
  focus. The text model emits toxicity only, so `spam` (text) and `violence`
  (image) scores currently return `0.0`; a second model per signal is the
  documented extension point in `inference/*/app/model.py`.
- **Long texts are scored sentence by sentence**: the model scores a sequence
  as a whole, so benign context dilutes a single toxic sentence (a threat
  scoring 0.98 alone fell to 0.46 after ~1,500 benign characters). Texts over
  128 tokens are split into sentence chunks of at most 64 tokens, also scored
  whole when they fit in 512 tokens, and the max wins: the same threat now
  scores 0.96–0.98 anywhere in a 10,000-character text, while 9,000 benign
  characters stay at 0.0004. Measured at 0.5 vCPU with one onnxruntime thread:
  ~1.7 s for 10,000 characters, hence the 5 s gateway timeout on AWS. Limits:
  a toxic phrase fused with unpunctuated text scores lower (0.79 in one test),
  scores shift slightly with batching (int8 model), and pathological input
  (10,000 emoji) takes ~10 s at 0.5 vCPU, beyond that timeout.
- **The Grafana screenshot is from a local, synthetic run**, not from the AWS
  deployment or the k6 benchmark; the AWS stack's dashboards were not captured.
- **The AWS environment is deployed on demand, not left running.** The first
  real `terraform apply` ran 2026-07-11 (ca-central-1, 61 resources, 4 min 20 s)
  and the API was validated live through the ALB before `terraform destroy`
  (3 min 02 s) per the cost rule below — see
  [`infra/README.md`](infra/README.md#deploy--destroy-procedure) for the full
  timing. There is no standing demo stack to point at; redeploying for a live
  check is the expected workflow (see [Run it](#run-it)).

## Contact

Live demo (the full AWS stack) available on request —
[LinkedIn](https://www.linkedin.com/in/rivierematthieu/).
