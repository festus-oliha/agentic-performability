#!/usr/bin/env python3
"""
Generates the run lists (experimental designs) of Section 3.10 as CSV files.

  screening  2^(7-3) Resolution IV fractional factorial, 16 configurations (Section 3.10.1)
  factorial  control x load x fault x replicas = 48 cells (Section 3.10.2)
  retry      gateway retries x service retries = 4 cells (Section 3.10.2)

Each configuration is repeated --reps times and the full run order is randomised with --seed,
so that time-dependent effects are spread across conditions (Montgomery, 2020).

Examples:
  python harness/make_design.py screening --reps 5  --seed 2026 --out designs/screening.csv
  python harness/make_design.py factorial --reps 10 --seed 2027 --out designs/factorial.csv \
         --fix retries=1 --fix bulkhead_max=25
  python harness/make_design.py retry     --reps 10 --seed 2028 --out designs/retry.csv
"""
import argparse
import csv
import itertools
import os
import random

CRITICAL_DEADLINE_MS = 200  # D_critical, Table 3.2

# Defaults used whenever a factor is not varied in an experiment.
DEFAULTS = {
    "control": "C1",           # C0 = no resilience patterns, C1 = static patterns
    "load_frac": 0.8,          # fraction of the sustainable load L* (Equation 3.5)
    "fault": "crash",          # none | crash | latency | cpu
    "replicas": 1,             # minReplicas of each service
    "cb_failure_rate": 50,
    "retries": 1,
    "timeout_ms": 400,
    "bulkhead_max": 25,
    "hpa_target": 70,
    "kong_retries": 0,
}

COLUMNS = ["run_id", "experiment", "config_no", "rep", "seed"] + list(DEFAULTS.keys())


def screening():
    """2^(7-3) design: base factors A-D full factorial, generators E=ABC, F=BCD, G=ACD (Resolution IV)."""
    levels = {
        "A": ("replicas", 1, 3),
        "B": ("load_frac", 0.5, 1.1),
        "C": ("cb_failure_rate", 25, 50),
        "D": ("retries", 1, 3),
        "E": ("timeout_ms", int(0.5 * CRITICAL_DEADLINE_MS), int(2 * CRITICAL_DEADLINE_MS)),
        "F": ("bulkhead_max", 10, 50),
        "G": ("hpa_target", 50, 80),
    }
    configs = []
    for a, b, c, d in itertools.product((-1, 1), repeat=4):
        coded = {"A": a, "B": b, "C": c, "D": d, "E": a * b * c, "F": b * c * d, "G": a * c * d}
        cfg = dict(DEFAULTS, control="C1", fault="crash")
        for letter, x in coded.items():
            name, low, high = levels[letter]
            cfg[name] = low if x < 0 else high
        cfg.update({f"coded_{k}": v for k, v in coded.items()})
        configs.append(cfg)
    return configs


def factorial():
    configs = []
    for control, load, fault, reps in itertools.product(
            ("C0", "C1"), (0.5, 0.8, 1.1), ("none", "crash", "latency", "cpu"), (1, 3)):
        configs.append(dict(DEFAULTS, control=control, load_frac=load, fault=fault, replicas=reps))
    return configs


def retry():
    configs = []
    for kong, svc in itertools.product((0, 3), (0, 3)):
        configs.append(dict(DEFAULTS, control="C1", load_frac=1.1, fault="latency",
                            kong_retries=kong, retries=svc))
    return configs


def parse_fix(items):
    fixed = {}
    for item in items or []:
        key, _, value = item.partition("=")
        if key not in DEFAULTS:
            raise SystemExit(f"--fix: unknown factor '{key}'. Known: {', '.join(DEFAULTS)}")
        fixed[key] = type(DEFAULTS[key])(value) if not isinstance(DEFAULTS[key], str) else value
    return fixed


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("experiment", choices=["screening", "factorial", "retry"])
    ap.add_argument("--reps", type=int, required=True, help="replications per configuration")
    ap.add_argument("--seed", type=int, required=True, help="seed for the random run order")
    ap.add_argument("--out", required=True, help="output CSV path")
    ap.add_argument("--fix", action="append", help="override a fixed factor, e.g. --fix retries=1")
    args = ap.parse_args()

    configs = {"screening": screening, "factorial": factorial, "retry": retry}[args.experiment]()
    fixed = parse_fix(args.fix)
    for cfg in configs:
        for k, v in fixed.items():
            # A fix never overrides a factor that this experiment varies.
            if len({c[k] for c in configs}) == 1:
                cfg[k] = v

    rng = random.Random(args.seed)
    runs = []
    for i, cfg in enumerate(configs, start=1):
        for rep in range(1, args.reps + 1):
            runs.append(dict(cfg, config_no=i, rep=rep, seed=rng.randint(1, 2**31 - 1)))
    rng.shuffle(runs)

    prefix = {"screening": "SCR", "factorial": "FAC", "retry": "RTY"}[args.experiment]
    extra = sorted({k for r in runs for k in r if k.startswith("coded_")})
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS + extra)
        w.writeheader()
        for n, r in enumerate(runs, start=1):
            r["run_id"] = f"{prefix}-{n:03d}"
            r["experiment"] = args.experiment
            w.writerow({k: r.get(k, "") for k in COLUMNS + extra})

    print(f"Wrote {len(runs)} runs ({len(configs)} configurations x {args.reps} reps) to {args.out}")
    print(f"Estimated time at ~15 min per run: {len(runs) * 15 / 60:.1f} hours")


if __name__ == "__main__":
    main()
