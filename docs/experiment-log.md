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
## 2026-12-02: Screening re-analysed with corrected script
- MTTD (fault window, > pre-fault mean + 3 SD): reaction detected in 23 of 80 runs (13/40 with 1 replica, 10/40 with 3); median 9.5 s.
- Mean Y_pre 0.9978, Y_fault 0.9982, Y_FR 0.9985; Y_fault slightly higher than Y_pre (Wilcoxon p = 0.01): the brief crash had no measurable harmful effect.
- ANOVA on Y_FR: same top effects as Y (Load x Timeout 0.18, Load 0.17, Timeout 0.08).
## 2026-11-28 to 2026-11-30: Screening experiment (SCR-001 to SCR-080)

**Run**
- Command: `python3 harness/run_experiment.py run designs/screening.csv`
- Started: 28 Nov 2026, [fill start time]. Finished: 30 Nov 2026, before 04:16.
- Runs completed: 80 of 80; no failed runs.
- Raw results: about 34 GB (1.2 GB zipped). Backed up to `~/results_backup_screening_20261130` [and external drive / Google Drive: fill in].

**Analysis**
- `python3 analysis/performability.py results/screening`, which writes `summary.csv`.
- Sensitivity: `--alpha 0.3` gives `summary_a03.csv`; `--alpha 0.7` gives `summary_a07.csv`.
- ANOVA on logit(Y), main effects plus 7 two-factor alias chains, with beta regression as a check.
- Design generators confirmed: E = ABC, F = BCD, G = ACD (Resolution IV).

**Results**
- Y range across runs: 0.9915 to 1.0000 (mean 0.9982).
- Significant effects:
  - Load: η²p = 0.34, p < 0.001.
  - Load × Timeout, aliased with AC and DG: η²p = 0.23, p < 0.001.
  - Timeout: η²p = 0.12, p = 0.004.
- Same top effects at α = 0.3 and α = 0.7; beta regression agrees.
- Timeout 100 ms against 400 ms: Y = 0.9993 vs 0.9988 at 0.5 L*; Y = 0.9960 vs 0.9986 at 1.1 L*.
- Not significant: replicas, CB threshold, retries, bulkhead, HPA target.

**Issue found: the crash fault has almost no effect**
- Mean Y before the fault was 0.9983; during the fault window it was 0.9984.
- r(t) dips below 0.99 happen at the same rate before, during and after the fault (about 0.3 per minute), so they come from machine noise.
- MTTR was 5 s, the measurement floor, in 78 of 80 runs.
- MTTD was missing in 24 runs. Other values reached up to 420 s, picking up noise rather than the fault, so the MTTD method needs a fix.

## 2026-11-30: Crash verification (manual)
- Applied `chaos/crash.yaml` (RUN_ID = check1) while watching `kubectl -n apm get pods -l app=triage -w` with 3 replicas.
- Pod `triage-...-wnjlj` was terminated immediately.
- Replacement `triage-...-f46dc` was created at once, Running at 2 s and Ready (1/1) at about 7 s.
- Conclusion: the pod-kill works, but the fault lasts about 7 s, not the 120 s set in the protocol (Chapter Three).
- Test object removed: `kubectl -n apm delete podchaos crash-check1`.

## 2026-11-30: Decision pending
- Brief given to the supervisor. Option B is recommended: a sustained crash (Chaos Mesh pod-failure, 120 s) for the full factorial.
- Also planned: an MTTD fix (fault window only) and Y reported over the fault and recovery period.
- Supervisor decision: Option B approved, together with the measurement corrections; date: 2 December 2026.

## 2026-12-02: Supervisor decision
- Option B approved: sustained crash (Chaos Mesh pod-failure, 120 s) for the full factorial and retry experiments.
- Also approved: MTTD counts only reactions inside the fault window (above pre-fault mean + 3 SD); Y also reported for pre-fault, fault and fault+recovery periods (Y_pre, Y_fault, Y_FR).
- chaos/crash.yaml changed to pod-failure; screening version kept as chaos/crash-podkill.yaml.
- Chapter Three updated (Table 3.4, Sections 3.5 and 3.10.1).

## 2026-12-02: Screening re-analysed with corrected script
- MTTD (fault window, > pre-fault mean + 3 SD): reaction detected in 23 of 80 runs (13/40 with 1 replica, 10/40 with 3); median 9.5 s.
- Mean Y_pre 0.9978, Y_fault 0.9982, Y_FR 0.9985; Y_fault slightly higher than Y_pre (Wilcoxon p = 0.01): the brief crash had no measurable harmful effect.
- ANOVA on Y_FR: same top effects as Y (Load x Timeout 0.18, Load 0.17, Timeout 0.08).

## 2026-12-03: Pilot runs of the sustained crash (FAC-032 settings: C1, 1.1 L*, 1 replica)
- Pilot 1, pod-failure mode one (120 s): autoscaler had already scaled Triage to 4; one replica down (4 -> 3) for 120 s; r(t) stayed about 1.0 (min 0.993). No measurable effect. Results: results/pilot/FAC-032-mode-one.
- Pilot 2, pod-failure mode all (120 s): Triage 0 ready from 0 to 120 s, back to 4 at about 135 s; r(t) fell to 0.82 for the whole fault (matches the prediction 1 - 0.357 x 0.5 with all critical alerts degraded); recovered about 10 s after the fault ended. Results: results/pilot/FAC-032-mode-all.
- Decision: crash = all Triage replicas unavailable for 120 s (common-mode failure). Table 3.4 updated. Supervisor informed.
- Note: under load the autoscaler scales every service to 3-4 replicas before the fault, so the replicas factor mainly sets the starting count.

## 2026-12-03: Factorial interrupted by Windows reboot
- Started 2026-12-02 night [time]; laptop rebooted on its own overnight (Windows Update).
- Completed runs kept; the interrupted run was deleted and re-run. Leftover chaos objects removed.
- Windows updates paused for the experiment period. Restarted 2026-12-03 [time].

## 2026-12-11: Factorial round 2 completed (latency and CPU cells re-run)
- 240 latency/CPU runs re-run with the built-in fault switch (image apm-service:0.2.0); FAC-412 interrupted by a Windows restart on 2026-12-11 and re-run.
- Analysis: summary_round2.csv (alpha 0.5), summary_round2_a03.csv, summary_round2_a07.csv; round-1 crash/none results in summary_round1.csv.
- Raw data archived: D:\apm_raw\factorial_round2_raw.tar.zst (91.9 GB -> 3.0 GB, verified); k6.csv deleted; WSL disk compacted.
