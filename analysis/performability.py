#!/usr/bin/env python3
"""
Computes the performability measures of Section 3.5 from the k6 request records.

  Equation (3.1)  request score   q_i = 1 (correct, on time), alpha (degraded, on time), 0 otherwise
  Equation (3.2)  reward rate     r(t) = sum_k w_k sum_i q_i / sum_k w_k n_k(t), per window of DELTA s
  Equation (3.3)  performability  Y = mean of r(t) over the measured period
  Equation (3.6)  MTTD            first reaction inside the fault window, above the pre-fault level
                                  (mean + 3 SD of the 300 s before injection; Prometheus exports)
  Equation (3.7)  MTTR            first window after injection where r(t) >= 95% of the pre-fault
                                  mean for 3 consecutive windows

Usage
  python analysis/performability.py results/screening              # one experiment folder
  python analysis/performability.py results/screening --alpha 0.3 --w-critical 10   # sensitivity

Besides Y over the whole measured period, each run also gets Y_pre (steady state before the
fault), Y_fault (while the fault is active) and Y_FR (fault and recovery period).

Writes <folder>/summary.csv (one row per run) and <run>/reward_rate.csv (r(t) per window).
Only the Python standard library is needed.
"""
import argparse
import csv
import json
import math
from pathlib import Path

PARAMS = {
    "alpha": 0.5,                                   # credit for a degraded response (Table 3.2)
    "weights": {"critical": 5.0, "routine": 1.0},   # w_k
    "deadlines_ms": {"critical": 200.0, "routine": 2000.0},  # D_k
    "delta_s": 5,                                   # window length
    "recovery_fraction": 0.95,
    "recovery_windows": 3,
    "baseline_s": 300,                              # pre-fault period used as the reference
}


# ---------------------------------------------------------------- reading k6 output
def _tags(row):
    """k6 CSV puts custom tags either in their own column or in 'extra_tags' (k=v&k=v)."""
    tags = {}
    extra = row.get("extra_tags") or ""
    for part in extra.split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            tags[k] = v
    for k in ("cls", "outcome"):
        if row.get(k):
            tags[k] = row[k]
    return tags


def read_requests(k6_csv):
    """Returns a list of (timestamp_s, latency_ms, cls, outcome) for every request."""
    reqs = []
    with open(k6_csv, newline="") as f:
        for row in csv.DictReader(f):
            if row.get("metric_name") != "apm_latency":
                continue
            t = _tags(row)
            ts = float(row["timestamp"])
            if ts > 1e12:       # milliseconds
                ts /= 1000.0
            reqs.append((ts, float(row["metric_value"]), t.get("cls", "routine"), t.get("outcome", "failed")))
    reqs.sort()
    return reqs


# ---------------------------------------------------------------- equations
def score(latency_ms, cls, outcome, p=PARAMS):
    """Equation (3.1)."""
    if latency_ms > p["deadlines_ms"].get(cls, math.inf):
        return 0.0
    if outcome == "ok":
        return 1.0
    if outcome == "degraded":
        return p["alpha"]
    return 0.0


def reward_rate(reqs, t_start, t_end, p=PARAMS):
    """Equation (3.2): list of (window_start_s, r, n_requests) over [t_start, t_end)."""
    delta = p["delta_s"]
    n_windows = max(1, int((t_end - t_start) // delta))
    num = [0.0] * n_windows
    den = [0.0] * n_windows
    cnt = [0] * n_windows
    for ts, lat, cls, outcome in reqs:
        if ts < t_start or ts >= t_start + n_windows * delta:
            continue
        i = int((ts - t_start) // delta)
        w = p["weights"].get(cls, 1.0)
        num[i] += w * score(lat, cls, outcome, p)
        den[i] += w
        cnt[i] += 1
    out = []
    for i in range(n_windows):
        # A window with no completed requests delivered no service: r = 0.
        out.append((t_start + i * delta, num[i] / den[i] if den[i] > 0 else 0.0, cnt[i]))
    return out


def performability(windows):
    """Equation (3.3): time average of r(t)."""
    return sum(r for _, r, _ in windows) / len(windows) if windows else float("nan")


def mttr(windows, t_inj, p=PARAMS):
    """Equation (3.7) for one fault: seconds from injection to sustained recovery (None if never)."""
    if t_inj is None:
        return None
    before = [r for t, r, _ in windows if t + p["delta_s"] <= t_inj]
    if not before:
        return None
    target = p["recovery_fraction"] * (sum(before) / len(before))
    after = [(t, r) for t, r, _ in windows if t >= t_inj]
    k = p["recovery_windows"]
    for i in range(len(after) - k + 1):
        if all(r >= target for _, r in after[i:i + k]):
            return max(0.0, after[i][0] - t_inj)
    return None


def _metric_by_time(path):
    """Sums every series of one Prometheus export per timestamp: {timestamp: value}."""
    totals = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            try:
                ts, val = float(row["timestamp"]), float(row["value"])
            except (KeyError, ValueError):
                continue
            if math.isnan(val):
                continue
            totals[ts] = totals.get(ts, 0.0) + val
    return totals


def mttd(run_dir, t_inj, t_fault_end=None, p=PARAMS):
    """Equation (3.6) for one fault: first Prometheus sample inside the fault window that shows a
    reaction (timeouts, circuit-breaker rejections, downstream failures or an open breaker) clearly
    above the pre-fault level.

    A sample counts as a reaction when it lies in [t_inj, t_fault_end] and exceeds the pre-fault
    mean by more than three standard deviations (computed over the steady-state period before
    injection) and is above zero. Returns None when no reaction is seen in the fault window."""
    if t_inj is None:
        return None
    t_end = t_fault_end if t_fault_end else t_inj + 120
    first = None
    for name in ("timeouts_rate", "cb_rejected_rate", "downstream_fail_rate", "cb_state"):
        path = run_dir / f"prom_{name}.csv"
        if not path.exists():
            continue
        series = _metric_by_time(path)
        base = [v for ts, v in series.items() if t_inj - p["baseline_s"] <= ts < t_inj]
        if base:
            mean = sum(base) / len(base)
            sd = math.sqrt(sum((v - mean) ** 2 for v in base) / max(1, len(base) - 1))
            threshold = mean + 3 * sd
        else:
            threshold = 0.0
        for ts in sorted(series):
            if t_inj <= ts <= t_end and series[ts] > threshold and series[ts] > 0:
                if first is None or ts < first:
                    first = ts
                break
    return None if first is None else first - t_inj


def window_mean(windows, t_from, t_to):
    """Mean r(t) over the windows that start in [t_from, t_to)."""
    rs = [r for t, r, _ in windows if t_from <= t < t_to]
    return sum(rs) / len(rs) if rs else float("nan")


def percentile(values, q):
    if not values:
        return float("nan")
    s = sorted(values)
    k = (len(s) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return s[lo] if lo == hi else s[lo] + (s[hi] - s[lo]) * (k - lo)


# ---------------------------------------------------------------- per run / per folder
def analyse_k6_csv(k6_csv, measure_from_s=0.0, t_inj=None, p=PARAMS, t_start_abs=None):
    reqs = read_requests(k6_csv)
    if not reqs:
        raise ValueError(f"No apm_latency records in {k6_csv}")
    t_first, t_last = reqs[0][0], reqs[-1][0]
    t_start = t_start_abs if t_start_abs else t_first + measure_from_s
    windows = reward_rate(reqs, t_start, t_last + 1, p)
    measured = [r for r in reqs if r[0] >= t_start]

    def cls_stats(cls):
        rs = [r for r in measured if r[2] == cls]
        if not rs:
            return float("nan"), float("nan"), float("nan")
        q = [score(lat, c, o, p) for _, lat, c, o in rs]
        missed = sum(1 for x in q if x == 0.0) / len(rs)
        return sum(q) / len(q), missed, percentile([lat for _, lat, _, _ in rs], 0.99)

    y_c, miss_c, p99_c = cls_stats("critical")
    y_r, miss_r, p99_r = cls_stats("routine")
    duration = max(1.0, t_last - t_start)
    return {
        "Y": performability(windows),
        "Y_critical_requests": y_c,
        "Y_routine_requests": y_r,
        "miss_rate_critical": miss_c,
        "miss_rate_routine": miss_r,
        "p99_critical_ms": p99_c,
        "p99_routine_ms": p99_r,
        "throughput_ok_rps": sum(1 for r in measured if r[3] == "ok") / duration,
        "degraded_share": sum(1 for r in measured if r[3] == "degraded") / max(1, len(measured)),
        "requests": len(measured),
        "MTTR_s": mttr(windows, t_inj, p),
        "_windows": windows,
    }


def analyse_run(run_dir, p=PARAMS):
    meta = json.loads((run_dir / "meta.json").read_text())
    k6_csv = run_dir / "k6.csv"
    # Measurement starts after the warm-up (relative to the first request).
    warm = meta.get("protocol_s", {}).get("warmup", 0)
    res = analyse_k6_csv(k6_csv, measure_from_s=warm, t_inj=meta.get("t_inj"), p=p,
                         t_start_abs=meta.get("t_measure_start"))
    t_inj, t_fault_end = meta.get("t_inj"), meta.get("t_fault_end")
    res["MTTD_s"] = mttd(run_dir, t_inj, t_fault_end, p)
    # Performability over separate periods of the run (same Equation 3.3, shorter T):
    #   Y_pre   steady state before injection
    #   Y_fault while the fault is active
    #   Y_FR    fault and recovery period together (injection to end of run)
    w = res["_windows"]
    if t_inj:
        res["Y_pre"] = window_mean(w, t_inj - p["baseline_s"], t_inj)
        res["Y_fault"] = window_mean(w, t_inj, t_fault_end or t_inj + 120)
        res["Y_FR"] = window_mean(w, t_inj, math.inf)
    else:  # fault-free runs: use the same clock positions so cells are comparable
        t0 = meta.get("t_measure_start") or (w[0][0] if w else 0)
        steady = meta.get("protocol_s", {}).get("steady", 300)
        fault = meta.get("protocol_s", {}).get("fault", 120)
        res["Y_pre"] = window_mean(w, t0, t0 + steady)
        res["Y_fault"] = window_mean(w, t0 + steady, t0 + steady + fault)
        res["Y_FR"] = window_mean(w, t0 + steady, math.inf)
    with open(run_dir / "reward_rate.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["window_start", "seconds_from_measure_start", "r", "requests"])
        t_ref = res["_windows"][0][0] if res["_windows"] else 0
        for t, r, n in res["_windows"]:
            w.writerow([f"{t:.0f}", f"{t - t_ref:.0f}", f"{r:.6f}", n])
    del res["_windows"]
    return meta, res


FACTOR_COLS = ["run_id", "experiment", "config_no", "rep", "seed", "control", "load_frac", "fault",
               "replicas", "cb_failure_rate", "retries", "timeout_ms", "bulkhead_max", "hpa_target",
               "kong_retries", "rate_rps"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", help="results/<experiment> folder containing one sub-folder per run")
    ap.add_argument("--alpha", type=float, default=PARAMS["alpha"])
    ap.add_argument("--w-critical", type=float, default=PARAMS["weights"]["critical"])
    ap.add_argument("--d-critical-ms", type=float, default=PARAMS["deadlines_ms"]["critical"])
    ap.add_argument("--d-routine-ms", type=float, default=PARAMS["deadlines_ms"]["routine"])
    ap.add_argument("--out", help="output CSV (default <folder>/summary.csv)")
    args = ap.parse_args()

    p = json.loads(json.dumps(PARAMS))
    p["alpha"] = args.alpha
    p["weights"]["critical"] = args.w_critical
    p["deadlines_ms"] = {"critical": args.d_critical_ms, "routine": args.d_routine_ms}

    folder = Path(args.folder)
    rows = []
    for run_dir in sorted(d for d in folder.iterdir() if (d / "meta.json").exists()):
        try:
            meta, res = analyse_run(run_dir, p)
        except Exception as e:
            print(f"{run_dir.name}: skipped ({e})")
            continue
        coded = {k: v for k, v in meta.items() if k.startswith("coded_")}
        rows.append({**{k: meta.get(k, "") for k in FACTOR_COLS}, **coded, **res})
        print(f"{run_dir.name}: Y={res['Y']:.4f} Y_FR={res['Y_FR']:.4f} "
              f"MTTR={res['MTTR_s']} MTTD={res['MTTD_s']}")

    if not rows:
        raise SystemExit("No analysable runs found.")
    out = Path(args.out) if args.out else folder / "summary.csv"
    cols = list(rows[0].keys())
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    print(f"\n{len(rows)} runs -> {out}  (alpha={p['alpha']}, w_critical={p['weights']['critical']})")


if __name__ == "__main__":
    main()
