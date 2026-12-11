#!/usr/bin/env python3
"""
Automation harness: executes experimental runs following the run protocol of Section 3.10.4.

  1. Configure the cluster for the run (resilience settings, replicas, autoscaler, gateway retries).
  2. Redeploy everything from scratch (fresh database, fresh JVMs, closed circuit breakers).
  3. Start the k6 workload (open model) for warm-up + steady + fault + recovery.
  4. Inject the fault at minute 8 and remove it after 2 minutes.
  5. Wait for the workload to finish, then export Prometheus time series.
  6. Save run metadata (all factor levels, seed and the exact fault timestamps).

Sub-commands
  run       execute every run in a design CSV (resumable: finished runs are skipped)
  capacity  step-load test without faults to find the sustainable load L* (Equation 3.5)

Examples
  python harness/run_experiment.py capacity --rates 10,20,40,60,80,100
  python harness/run_experiment.py run designs/screening.csv
  python harness/run_experiment.py run designs/screening.csv --dry-run           # print commands only
  python harness/run_experiment.py run designs/screening.csv --time-scale 0.2    # 3-minute pilot runs

Requires kubectl and k6 on PATH, and the cluster from scripts/setup-cluster.sh.
"""
import argparse
import csv
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NS = "apm"
SERVICES = ["ingest", "triage", "alert", "notification"]
CALLERS = ["ingest", "triage", "alert"]  # services that use Resilience4j for their downstream call

# Run protocol (seconds), Section 3.10.4
WARMUP, STEADY, FAULT, RECOVERY = 180, 300, 120, 300

# Built-in faults (Table 3.4): target service and settings sent to POST /admin/fault.
APP_FAULTS = {
    "latency": ("triage", {"delayMs": 200, "jitterMs": 10}),   # +200 ms on Triage -> Alert calls
    "cpu": ("alert", {"cpuWorkers": 2, "cpuLoad": 90}),        # 90% load from 2 threads in Alert
}
APP_FAULT_RESEND_S = 15

PROMETHEUS = os.environ.get("PROMETHEUS_URL", "http://localhost:9090")
GATEWAY = os.environ.get("GATEWAY", "http://localhost:8000")

# Time series exported after every run (5 s resolution)
PROM_QUERIES = {
    "cb_state": 'max by (service) (apm_resilience_cb_state)',
    "cb_failure_rate": 'max by (service) (apm_resilience_cb_failure_rate)',
    "retries_rate": 'sum by (service) (rate(apm_resilience_retries_total[15s]))',
    "timeouts_rate": 'sum by (service) (rate(apm_resilience_timeouts_total[15s]))',
    "cb_rejected_rate": 'sum by (service) (rate(apm_resilience_cb_not_permitted_total[15s]))',
    "bulkhead_rejected_rate": 'sum by (service) (rate(apm_resilience_bulkhead_rejected_total[15s]))',
    "downstream_fail_rate": 'sum by (service) (rate(apm_downstream_failures_total[15s]))',
    "ready_replicas": 'count by (app) (up{job="apm-pods"} == 1)',
    "cpu_usage": 'avg by (service) (process_cpu_usage)',
    "heap_bytes": 'sum by (service) (jvm_memory_used_bytes{area="heap"})',
    "fault_delay_ms": 'max by (service) (apm_fault_delay_ms)',
    "fault_cpu_workers": 'sum by (service) (apm_fault_cpu_workers)',
}


class Runner:
    def __init__(self, dry_run=False, time_scale=1.0):
        self.dry = dry_run
        self.scale = time_scale

    # ------------------------------------------------------------------ shell helpers
    def sh(self, cmd, input_text=None, check=True, capture=False):
        printable = cmd if isinstance(cmd, str) else " ".join(shlex.quote(c) for c in cmd)
        print(f"  $ {printable}")
        if self.dry:
            return ""
        res = subprocess.run(cmd, input=input_text, text=True, shell=isinstance(cmd, str),
                             capture_output=capture, check=check)
        return res.stdout if capture else ""

    def kubectl(self, *args, **kw):
        return self.sh(["kubectl", "-n", NS, *args], **kw)

    def sleep_until(self, t_target, label):
        delay = t_target - time.time()
        print(f"  ... waiting {max(0, delay):.0f} s ({label})")
        if not self.dry and delay > 0:
            time.sleep(delay)

    def secs(self, s):
        return max(10, int(round(s * self.scale)))

    # ------------------------------------------------------------------ run steps
    def configure(self, row):
        # Optional design column: latency-fault delay in ms (default APP_FAULTS["latency"], 200 ms)
        self.fault_override = ({"delayMs": int(row["fault_delay_ms"])}
                               if row.get("fault_delay_ms") and row["fault"] == "latency" else {})
        """Step 1: apply factor levels to the cluster."""
        patterns = "false" if row["control"] == "C0" else "true"
        data = {
            "PATTERNS_ENABLED": patterns,
            "CB_FAILURE_RATE": row["cb_failure_rate"],
            "CB_WINDOW": "20",
            "CB_MIN_CALLS": "10",
            "CB_OPEN_MS": "5000",
            "RETRIES": row["retries"],
            "RETRY_WAIT_MS": "20",
            "TIMEOUT_MS": row["timeout_ms"],
            "BULKHEAD_MAX": row["bulkhead_max"],
            "BULKHEAD_WAIT_MS": "0",
            "FALLBACK_ENABLED": "false" if row["control"] == "C0" else "true",
        }
        cm = {"apiVersion": "v1", "kind": "ConfigMap",
              "metadata": {"name": "apm-resilience", "namespace": NS},
              "data": {k: str(v) for k, v in data.items()}}
        self.sh(["kubectl", "apply", "-f", "-"], input_text=json.dumps(cm))

        replicas = int(row["replicas"])
        hpa_target = int(row["hpa_target"])
        # Delete the autoscalers first. Otherwise an HPA keeps the replica count it reached in the
        # previous run (scale-down waits about 5 minutes), so runs would not start from the same state.
        self.kubectl("delete", "hpa", "--all", "--ignore-not-found")
        for svc in SERVICES:
            self.kubectl("scale", f"deploy/{svc}", f"--replicas={replicas}")
        # The autoscalers are re-created in redeploy(), after the fresh pods are running, so that
        # CPU readings left over from the previous run cannot scale the new run up immediately.
        self.pending_hpas = []
        for svc in SERVICES:
            self.pending_hpas.append({
                "apiVersion": "autoscaling/v2", "kind": "HorizontalPodAutoscaler",
                "metadata": {"name": svc, "namespace": NS},
                "spec": {"scaleTargetRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": svc},
                         "minReplicas": replicas, "maxReplicas": max(4, replicas),
                         "metrics": [{"type": "Resource", "resource": {
                             "name": "cpu", "target": {"type": "Utilization",
                                                       "averageUtilization": hpa_target}}}]}})

        # Gateway retries (Kong declarative config)
        kong_yml = (ROOT / "k8s/base/kong.yaml").read_text()
        decl = kong_yml.split("kong.yml: |", 1)[1].split("\n---", 1)[0]
        decl = decl.replace("retries: 0", f"retries: {int(row['kong_retries'])}")
        # Optional design column: gateway read timeout (retry-placement experiment; default 10 s)
        if row.get("kong_read_timeout_ms"):
            decl = decl.replace("read_timeout: 10000", f"read_timeout: {int(row['kong_read_timeout_ms'])}")
        decl = "\n".join(line[4:] if line.startswith("    ") else line for line in decl.splitlines())
        kong_cm = {"apiVersion": "v1", "kind": "ConfigMap",
                   "metadata": {"name": "kong-declarative", "namespace": NS},
                   "data": {"kong.yml": decl.strip() + "\n"}}
        self.sh(["kubectl", "apply", "-f", "-"], input_text=json.dumps(kong_cm))

    def redeploy(self):
        """Step 2: fresh state for every run."""
        # Database first, so the services find an empty, ready database when they start.
        self.kubectl("rollout", "restart", "deploy/postgres")
        self.kubectl("rollout", "status", "deploy/postgres", "--timeout=300s")
        for d in SERVICES + ["kong"]:
            self.kubectl("rollout", "restart", f"deploy/{d}")
        for d in SERVICES + ["kong"]:
            self.kubectl("rollout", "status", f"deploy/{d}", "--timeout=300s")
        if not self.dry:
            time.sleep(10)  # let probes settle and Prometheus discover the new pods
        for hpa in getattr(self, "pending_hpas", []):
            self.sh(["kubectl", "apply", "-f", "-"], input_text=json.dumps(hpa))
        self.kubectl("get", "deploy", "-l", "tier=apm")  # log the starting replica counts

    def inject(self, fault, run_id):
        """Crash: Chaos Mesh (Kubernetes makes the pods unavailable).
        Latency and CPU: the services' built-in fault switch, because Chaos Mesh's network-delay and
        stress faults reported success but had no effect on kind under WSL (verified 2026-12-08)."""
        if fault in APP_FAULTS:
            self.app_fault_send(fault, self.secs(FAULT))
            return fault
        text = (ROOT / "chaos" / "crash.yaml").read_text()
        text = text.replace("${RUN_ID}", run_id.lower()).replace("${FAULT_DURATION}", f"{self.secs(FAULT)}s")
        self.sh(["kubectl", "apply", "-f", "-"], input_text=text)
        return text

    def remove_fault(self, handle):
        if handle in APP_FAULTS:
            self.app_fault_clear(handle)
            return
        self.sh(["kubectl", "delete", "--ignore-not-found", "-f", "-"], input_text=handle, check=False)

    def pods(self, app):
        out = self.kubectl("get", "pods", "-l", f"app={app}", "--field-selector=status.phase=Running",
                           "-o", "name", capture=True, check=False)
        return [line.strip() for line in (out or "").splitlines() if line.strip()]

    def pod_post(self, pod, path, body):
        """POSTs JSON to a service's admin endpoint inside the pod (busybox wget is in the image)."""
        self.kubectl("exec", pod, "--", "wget", "-qO-", "--header", "Content-Type: application/json",
                     "--post-data", json.dumps(body), f"http://localhost:8080{path}", check=False)

    def app_fault_send(self, fault, remaining_s):
        target, params = APP_FAULTS[fault]
        body = dict(params, **getattr(self, "fault_override", {}), durationS=max(1, int(remaining_s)))
        for pod in self.pods(target):
            self.pod_post(pod, "/admin/fault", body)

    def app_fault_clear(self, fault):
        target, _ = APP_FAULTS[fault]
        for pod in self.pods(target):
            self.pod_post(pod, "/admin/fault/clear", {})

    def hold_fault(self, fault, t_until):
        """Keeps a built-in fault on every replica until t_until, re-sending it every
        APP_FAULT_RESEND_S so that replicas added by the autoscaler are affected too
        (re-sending the same fault only extends its end time)."""
        while not self.dry:
            left = t_until - time.time()
            if left <= 0:
                break
            time.sleep(min(APP_FAULT_RESEND_S, left))
            left = t_until - time.time()
            if fault in APP_FAULTS and left > 1:
                self.app_fault_send(fault, left)

    def export_prometheus(self, out_dir, t_start, t_end):
        """Step 5: save each query as CSV (timestamp, series labels, value)."""
        for name, query in PROM_QUERIES.items():
            print(f"  prometheus: {name}")
            if self.dry:
                continue
            params = urllib.parse.urlencode({"query": query, "start": f"{t_start:.0f}",
                                             "end": f"{t_end:.0f}", "step": "5"})
            try:
                with urllib.request.urlopen(f"{PROMETHEUS}/api/v1/query_range?{params}", timeout=30) as r:
                    payload = json.load(r)
            except Exception as e:  # keep going: the k6 data are the primary record
                print(f"    WARNING: could not export {name}: {e}")
                continue
            with open(out_dir / f"prom_{name}.csv", "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["timestamp", "series", "value"])
                for series in payload.get("data", {}).get("result", []):
                    label = ",".join(f"{k}={v}" for k, v in sorted(series["metric"].items()))
                    for ts, val in series["values"]:
                        w.writerow([ts, label, val])

    def k6_command(self, rate, duration_s, seed, csv_path):
        return ["k6", "run", "--quiet", "--out", f"csv={csv_path}",
                "-e", f"GATEWAY={GATEWAY}", "-e", f"RATE={rate}", "-e", f"DURATION={duration_s}s",
                "-e", f"SEED={seed}", "-e", "CRITICAL_SHARE=0.1",
                str(ROOT / "workload" / "apm.js")]

    # ------------------------------------------------------------------ one run
    def run_one(self, row, l_star, results_dir):
        run_id = row["run_id"]
        out = results_dir / run_id
        if (out / "meta.json").exists():
            print(f"[{run_id}] already done, skipping")
            return
        out.mkdir(parents=True, exist_ok=True)
        rate = round(float(row["load_frac"]) * l_star, 2)
        warm, steady, fault, rec = (self.secs(x) for x in (WARMUP, STEADY, FAULT, RECOVERY))
        total = warm + steady + fault + rec
        print(f"\n[{run_id}] {row['experiment']} control={row['control']} fault={row['fault']} "
              f"load={row['load_frac']}xL*={rate} req/s replicas={row['replicas']} ({total} s)")

        self.configure(row)
        self.redeploy()

        k6_csv = out / "k6.csv"
        cmd = self.k6_command(rate, total, row["seed"], k6_csv)
        print("  $ " + " ".join(shlex.quote(c) for c in cmd))
        t0 = time.time()
        proc = None if self.dry else subprocess.Popen(cmd, stdout=open(out / "k6_stdout.txt", "w"),
                                                      stderr=subprocess.STDOUT)
        t_inj = t_fault_end = None
        if row["fault"] != "none":
            self.sleep_until(t0 + warm + steady, "until fault injection")
            t_inj = time.time()
            chaos = self.inject(row["fault"], run_id)
            print(f"  ... fault active for {fault} s")
            self.hold_fault(row["fault"], t_inj + fault)
            self.remove_fault(chaos)
            t_fault_end = time.time()

        rc = 0
        if proc is not None:
            rc = proc.wait()
        t_end = time.time()
        self.export_prometheus(out, t0, t_end)

        meta = dict(row)
        meta.update({"rate_rps": rate, "l_star": l_star, "t0": t0, "t_measure_start": t0 + warm,
                     "t_inj": t_inj, "t_fault_end": t_fault_end, "t_end": t_end,
                     "protocol_s": {"warmup": warm, "steady": steady, "fault": fault, "recovery": rec},
                     "k6_exit_code": rc, "time_scale": self.scale})
        if not self.dry:
            (out / "meta.json").write_text(json.dumps(meta, indent=2))
        print(f"[{run_id}] finished (k6 exit code {rc})")


def load_lstar(args):
    if args.lstar:
        return float(args.lstar)
    cap = ROOT / "results" / "capacity.json"
    if cap.exists():
        return float(json.loads(cap.read_text())["l_star"])
    raise SystemExit("No sustainable load L* known. Run the 'capacity' sub-command first, or pass --lstar.")


def cmd_run(args):
    runner = Runner(args.dry_run, args.time_scale)
    l_star = load_lstar(args) if not args.dry_run else float(args.lstar or 50)
    rows = list(csv.DictReader(open(args.design)))
    results_dir = ROOT / "results" / Path(args.design).stem
    results_dir.mkdir(parents=True, exist_ok=True)
    print(f"{len(rows)} runs in {args.design}; L* = {l_star} req/s; results in {results_dir}")
    for row in rows:
        if args.only and row["run_id"] not in args.only:
            continue
        runner.run_one(row, l_star, results_dir)


def cmd_capacity(args):
    """Fault-free runs at increasing total rates; L* = highest rate with Y >= 0.95 (Equation 3.5)."""
    sys.path.insert(0, str(ROOT / "analysis"))
    from performability import analyse_k6_csv  # noqa: E402

    runner = Runner(args.dry_run, 1.0)
    out_dir = ROOT / "results" / "capacity"
    out_dir.mkdir(parents=True, exist_ok=True)
    defaults = {"control": "C1", "cb_failure_rate": 50, "retries": 1, "timeout_ms": 400,
                "bulkhead_max": 25, "hpa_target": 70, "kong_retries": 0, "replicas": args.replicas}
    points = []
    for rate in [float(r) for r in args.rates.split(",")]:
        print(f"\n[capacity] rate = {rate} req/s for {args.duration} s")
        runner.configure(defaults)
        runner.redeploy()
        k6_csv = out_dir / f"rate_{rate:g}.csv"
        runner.sh(runner.k6_command(rate, args.warmup + args.duration, 1, k6_csv))
        if args.dry_run:
            continue
        res = analyse_k6_csv(k6_csv, measure_from_s=args.warmup)
        print(f"[capacity] rate={rate}: Y={res['Y']:.4f}  p99 critical={res['p99_critical_ms']:.0f} ms")
        points.append({"rate": rate, **res})
        if res["Y"] < 0.95 and not args.continue_past:
            break
    if not points:
        return
    ok = [p["rate"] for p in points if p["Y"] >= 0.95]
    l_star = max(ok) if ok else None
    (ROOT / "results" / "capacity.json").write_text(json.dumps(
        {"l_star": l_star, "replicas": args.replicas, "points": points}, indent=2, default=float))
    print(f"\nSustainable load L* = {l_star} req/s (saved to results/capacity.json)")
    if l_star is None:
        print("Even the lowest rate missed Y >= 0.95: try lower rates.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="execute a design CSV")
    r.add_argument("design")
    r.add_argument("--lstar", help="sustainable load in req/s (default: results/capacity.json)")
    r.add_argument("--only", nargs="*", help="run only these run_ids")
    r.add_argument("--dry-run", action="store_true", help="print commands without executing")
    r.add_argument("--time-scale", type=float, default=1.0,
                   help="shrink the protocol for pilots, e.g. 0.2 gives ~3-minute runs")
    r.set_defaults(func=cmd_run)

    c = sub.add_parser("capacity", help="find the sustainable load L*")
    c.add_argument("--rates", default="10,20,30,40,60,80,100,120")
    c.add_argument("--duration", type=int, default=180, help="measured seconds per rate")
    c.add_argument("--warmup", type=int, default=60)
    c.add_argument("--replicas", type=int, default=1)
    c.add_argument("--continue-past", action="store_true", help="keep going after Y drops below 0.95")
    c.add_argument("--dry-run", action="store_true")
    c.set_defaults(func=cmd_capacity)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
