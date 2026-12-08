#!/usr/bin/env bash
# Checks the built-in latency and CPU faults (Table 3.4) before an experiment:
# times critical requests with no fault, with +200 ms latency on Triage -> Alert,
# and with 90% CPU load in Alert, then clears both. Run with the cluster up and no experiment running.
set -uo pipefail
cd "$(dirname "$0")/.."
GW=${GATEWAY:-http://localhost:8000}
N=${N:-20}

time_critical() {   # median end-to-end time (ms) of N critical requests
  for i in $(seq 1 "$N"); do
    curl -s -o /dev/null -w '%{time_total}\n' -X POST "$GW/vitals" -H 'Content-Type: application/json' \
      -d "{\"requestId\":\"chk-$1-$i\",\"patientId\":\"p00$i\",\"cls\":\"critical\",\"hr\":142,\"spo2\":88}"
  done | sort -n | awk '{a[NR]=$1} END {printf "%.0f ms (median of %d)\n", a[int((NR+1)/2)]*1000, NR}'
}

on_all() {          # $1 = app label, $2 = path, $3 = JSON body
  for pod in $(kubectl -n apm get pods -l "app=$1" --field-selector=status.phase=Running -o name); do
    echo -n "  $pod: "
    kubectl -n apm exec "$pod" -- wget -qO- --header 'Content-Type: application/json' \
      --post-data "$3" "http://localhost:8080$2"
    echo
  done
}

echo "== Baseline (no fault)"
echo -n "critical requests: "; time_critical base

echo; echo "== Latency fault: +200 ms on Triage -> Alert"
on_all triage /admin/fault '{"delayMs":200,"jitterMs":10,"durationS":120}'
echo -n "critical requests: "; time_critical lat
on_all triage /admin/fault/clear '{}'
echo -n "after clearing:    "; time_critical lat-off

echo; echo "== CPU fault: 2 threads at 90% in Alert"
on_all alert /admin/fault '{"cpuWorkers":2,"cpuLoad":90,"durationS":120}'
sleep 30   # let metrics-server catch up
echo -n "critical requests: "; time_critical cpu
kubectl -n apm top pod -l app=alert 2>/dev/null || echo "(kubectl top not available)"
on_all alert /admin/fault/clear '{}'

echo; echo "Done. Both faults cleared."
