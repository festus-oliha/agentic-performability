# Experiment Log

Chronological record of setup, verification and experimental runs for the Phase 1 testbed.
Add a dated entry for every session: what was run, what was observed, what was changed, and
where the evidence is. Never edit past entries; add a correction as a new entry instead.

Times are local (West Africa Time, UTC+01:00).

---

## 2026-11-27 — Environment setup

| Time | Event | Details | Evidence |
|---|---|---|---|
| ~13:00 | WSL 2 installed | Ubuntu installed with `wsl --install -d ubuntu`; Unix user `festus` created. | — |
| ~13:40 | Docker Desktop installed | Version 4.100.1, WSL 2 engine, Ubuntu integration enabled. Memory left at the WSL 2 default (half of 16 GB). | — |
| ~13:53 | Docker verified | `docker run hello-world` succeeded inside Ubuntu. | — |
| ~14:00 | Project moved into WSL | Copied from `C:\Research` to `~/research/agentic-performability-testbed`; Windows line endings removed from scripts. | — |
| ~14:10 | Git repository created and pushed | First commit pushed to `festus-oliha/agentic-performability` after re-authenticating with the GitHub CLI. | GitHub history |
| ~17:00 | Tools installed | kubectl, kind 0.24.0, Helm, k6. The k6 apt repository failed signature verification (`NO_PUBKEY C780D0BDB1A69C86`); k6 v2.4.0 installed from the official GitHub release instead. | `SETUP_GUIDE.md` |

## 2026-11-27 — Cluster deployment

| Time | Event | Details | Evidence |
|---|---|---|---|
| ~17:20 | First setup attempt failed | Docker Desktop was not running after a restart. Started Docker Desktop and re-ran. | — |
| ~17:45 | Java service built | Stage 4/6 (Maven build in Docker) succeeded on the first attempt. | — |
| ~17:50 | PostgreSQL, Kong and Prometheus stuck in `ContainerCreating` | Image pulls inside the cluster did not finish after 15 minutes. | `kubectl describe` output |
| ~18:00 | `kind load` failed | Errors `content digest ... not found` and `mismatched image rootfs and manifest layers` with Docker's containerd image store. | — |
| ~18:10 | Docker image store changed | Disabled "Use containerd for pulling and storing images". This hid the existing cluster; cluster re-created and third-party images pre-loaded with `kind load docker-image`. | — |
| ~18:40 | Testbed up; smoke test passed | Routine and critical readings both returned `"outcome":"ok"`; resilience settings readable from Ingest. | Smoke-test output |

## 2026-11-27 — Verification

| Time | Event | Details | Evidence |
|---|---|---|---|
| ~19:20 | Capacity round 1 (10–100 req/s) | Y = 1.0000 at 100 req/s, 0 failures in 24,002 requests. L* recorded as 100 only because it was the highest rate tested. | `results/capacity_round1.json` |
| ~19:38 | Pilot runs | SCR-001 and SCR-002 at 20% protocol length with a crash fault: Y = 0.9879 and 0.9944; MTTD 4.5 s and 3.9 s; MTTR 10.0 s and 5.0 s. Whole pipeline (configure, redeploy, workload, fault injection, export, analysis) verified. Results deleted afterwards. | Analysis output |
| ~21:38 | Capacity round 2 (100–500 req/s) | Collapse at 500 req/s: Y = 0.0283, 79% of requests failed, p99 critical = 10 s. L* recorded as 400. | `results/old/` |
| ~22:06 | Capacity 400–480, `--continue-past` | 480 req/s: Y = 0.9711, p99 critical = 4.6 s. Run log showed Ingest starting with **4 replicas** instead of 1. | `results/old/` |
| ~22:10 | **Problem found: autoscaler state carried over between runs** | The HPA kept replicas from the previous high-load run. Harness corrected to delete HPAs and scale deployments before each run. | Commit "Reset autoscalers before each run…" |
| ~23:17 | Fix 1 insufficient | Re-created HPAs immediately read leftover CPU and scaled to 4 again; 500 req/s gave Y = 0.9995 with 4 starting replicas (versus Y = 0.0283 with 1). | `results/old2/` |
| ~23:30 | Fix 2 | Harness changed to re-create HPAs only after the fresh pods are running, and to log starting replica counts. | Commit "Recreate autoscalers after redeploy…" |

## 2026-11-28 — Clean capacity measurement and L*

| Time | Event | Details | Evidence |
|---|---|---|---|
| ~03:50 | Capacity round 3 (clean) | Rates 300–500 with `--continue-past`, every run starting at 1 replica. Results below. | `results/capacity_round3_clean.json` |
| ~04:00 | **L* set to 350 req/s** | Deadline-aware definition (Equation 3.5): highest tested rate at which it and every lower tested rate have Y ≥ 0.95 and p99 critical ≤ 200 ms. 400 req/s fails the latency condition. Load levels: 175 / 280 / 385 req/s. | `results/capacity_final.json` |
| ~04:05 | Chapter Three updated | New Equation (3.5); run reset in protocol; 5-second resolution of MTTD/MTTR; validity threats (one run per rate; generator and cluster share the machine). | Chapter Three |

### Capacity round 3 results

| Rate (req/s) | Y | p99 critical (ms) | Critical missed |
|---|---|---|---|
| 300 | 0.9995 | 91 | 0.1% |
| 350 | 0.9998 | 51 | 0.1% |
| 400 | 0.9829 | 952 | 3.2% |
| 420 | 0.9992 | 93 | 0.2% |
| 440 | 0.0304 | 10,001 | 99.7% |
| 460 | 0.0313 | 10,001 | 99.5% |
| 480 | 0.0258 | 10,001 | 99.7% |
| 500 | 0.0236 | 10,002 | 99.8% |

---

## Template for new entries

```
## YYYY-MM-DD — <session title>

| Time | Event | Details | Evidence |
|---|---|---|---|
| HH:MM | Screening started | `run designs/screening.csv`; runs SCR-001 to SCR-0xx completed | `results/screening/` |
| HH:MM | Interrupted | Reason (heat, power, sleep); resumed at HH:MM | — |
```
## 2026-11-28 — Analysis pipeline verified

| Time | Event | Details | Evidence |
|---|---|---|---|
| ~16:20 | R analysis tested | anova.R on synthetic screening data (built-in effects for load and replicas only). ANOVA and beta regression both recovered exactly those two effects; others non-significant. betareg installed after adding build-essential and gfortran. | Terminal output |