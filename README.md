# Agentic Performability Testbed

Experimental testbed for the PhD study *Agentic AI-Driven Performability Control for Fault-Tolerant
Time-Critical Service-Based Systems* (Suraj Adegoke, Department of Software Engineering, Faculty of
Computing, University of Benin).

This repository implements **Phase 1** of the methodology (thesis Chapter Three): a remote patient
monitoring application on Kubernetes with static Resilience4j patterns, fault injection, an automated
harness for the factorial experiments, and the performability analysis. Phase 2 (the agentic control
plane) will be added under `agents/`.

## What is in the repository

| Folder | Contents | Thesis reference |
|---|---|---|
| `services/apm-service/` | Java 21 service (Javalin + Resilience4j) that runs as Ingest, Triage, Alert or Notification | Sections 3.4, 3.6 |
| `k8s/` | kind cluster, Kubernetes manifests, HPA, Kong gateway, Prometheus | Section 3.6, Table 3.3 |
| `chaos/` | Chaos Mesh fault templates: crash, latency, CPU stress | Section 3.8, Table 3.4 |
| `workload/` | k6 open-model workload (1 critical : 9 routine) | Section 3.7 |
| `harness/` | Design generator and run automation | Sections 3.10, 3.12 |
| `analysis/` | Performability measures (Python) and ANOVA (R) | Sections 3.5, 3.13 |
| `designs/` | Generated run lists (screening, factorial, retry) | Section 3.10 |
| `results/` | Experiment output (not committed to Git) | — |

### Application

```
k6 ──► Kong ──► Ingest ──► Triage ──► Alert ──► Notification
                  │                      │
                  └──────► PostgreSQL ◄──┘
```

- **Routine** readings: Ingest stores them and replies (deadline 2 s).
- **Critical** readings: Ingest → Triage → Alert → Notification (deadline 200 ms).
- Every service-to-service call is protected by Resilience4j in the order
  Retry → CircuitBreaker → Bulkhead → TimeLimiter.
- If the critical path fails and fallback is enabled, Ingest queues the alert and answers
  `"outcome": "degraded"` (partial credit α in Equation 3.1).
- `GET/POST /admin/config` on Ingest, Triage and Alert reads or changes the Resilience4j settings at
  runtime. Phase 2 agents will act through this endpoint.

## Prerequisites (16 GB RAM laptop)

On **Windows**, install [WSL 2](https://learn.microsoft.com/windows/wsl/install) with Ubuntu and
[Docker Desktop](https://docs.docker.com/desktop/) (enable WSL integration), then run everything
below inside the Ubuntu terminal. On macOS or Linux, use a normal terminal.

| Tool | Purpose | Install guide |
|---|---|---|
| Docker | builds the service image; runs kind | https://docs.docker.com/get-docker/ |
| kind | Kubernetes cluster in Docker | https://kind.sigs.k8s.io/docs/user/quick-start/#installation |
| kubectl | controls the cluster | https://kubernetes.io/docs/tasks/tools/ |
| Helm | installs Chaos Mesh | https://helm.sh/docs/intro/install/ |
| k6 | workload generator | https://grafana.com/docs/k6/latest/set-up/install-k6/ |
| Python 3.10+ | harness and analysis (standard library only) | already in Ubuntu/WSL |
| R (optional) | ANOVA in `analysis/anova.R` | https://cran.r-project.org/ |

Give Docker Desktop at least **8 GB of memory** (Settings → Resources).

You do **not** need Java or Maven on your machine: the Docker build compiles the service.

## Getting started

For a detailed walkthrough with checks after each step, see **[SETUP_GUIDE.md](SETUP_GUIDE.md)**.

```bash
# 1. Create the cluster and deploy everything (10–20 minutes the first time)
bash scripts/setup-cluster.sh

# 2. Check that both request classes work end to end
bash scripts/smoke-test.sh
```

Expected smoke-test output: `{"outcome":"ok","cls":"routine"}` and `{"outcome":"ok","cls":"critical"}`.

## Running the Phase 1 experiments

```bash
# 3. Find the sustainable load L* (Equation 3.5): fault-free runs at increasing rates
python3 harness/run_experiment.py capacity --rates 10,20,30,40,60,80,100

# 4. Pilot: two screening runs shortened to ~3 minutes, to check the pipeline
python3 harness/run_experiment.py run designs/screening.csv --time-scale 0.2 --only SCR-001 SCR-002
python3 analysis/performability.py results/screening
#    (delete results/screening before the real runs: rm -rf results/screening)

# 5. Screening experiment: 80 runs, ~20 hours, resumable if interrupted
python3 harness/run_experiment.py run designs/screening.csv
python3 analysis/performability.py results/screening
Rscript analysis/anova.R results/screening/summary.csv screening

# 6. Full factorial (fix the screening winners with --fix), then the retry-placement experiment
python3 harness/make_design.py factorial --reps 10 --seed 2027 --out designs/factorial.csv --fix retries=1
python3 harness/run_experiment.py run designs/factorial.csv
python3 harness/run_experiment.py run designs/retry.csv
```

Each run follows the protocol of Section 3.10.4: redeploy → 3 min warm-up → 5 min steady state →
fault at minute 8 for 2 min → 5 min recovery → export. Results for each run are written to
`results/<design>/<run_id>/`:

| File | Contents |
|---|---|
| `meta.json` | factor levels, seed, rate, exact fault injection and removal times |
| `k6.csv` | every request: time, latency, class, outcome |
| `prom_*.csv` | Prometheus time series (breaker state, retries, timeouts, replicas, CPU, heap) |
| `reward_rate.csv` | r(t) per 5-second window (Equation 3.2), written by the analysis |

`summary.csv` in each results folder has one row per run with Y (Equation 3.3), class-level miss
rates, p99 latency, throughput, MTTD (Equation 3.6) and MTTR (Equation 3.7).

### Sensitivity analysis (Section 3.14)

```bash
python3 analysis/performability.py results/factorial --alpha 0.3 --w-critical 10 \
        --out results/factorial/summary_a03_w10.csv
```

## Design files

| File | Runs | Hours (15 min/run) |
|---|---|---|
| `designs/screening.csv` | 16 configurations × 5 = 80 | ~20 |
| `designs/factorial.csv` | 48 cells × 10 = 480 | ~120 |
| `designs/retry.csv` | 4 cells × 10 = 40 | ~10 |

They were generated with seeds 2026 (screening), 2027 (factorial) and 2028 (retry); regenerating
with the same seeds gives the same run order.

## Notes

- **Memory:** each Java service replica uses about 150–200 MB (heap capped at 160 MB). With four
  services at up to 4 replicas each plus Kong, PostgreSQL, Prometheus and Chaos Mesh, the cluster
  fits within 8 GB given to Docker.
- **Gateway retries:** Kong retries only on connection errors and timeouts, not on HTTP 5xx.
- **Laptop sleep:** disable sleep during long experiments. If a run is interrupted, re-run the same
  command; finished runs are skipped.
- **Versions:** record the versions of Docker, kind, kubectl, Helm and k6 you use (thesis Section 3.6).

## Licence

To be decided by the author.
