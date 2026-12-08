#!/usr/bin/env bash
# Checks that the latency and CPU faults (Table 3.4) actually take effect.
# For each fault: time critical requests before and during the fault, show the Chaos Mesh status,
# then remove the fault. Run with the cluster up and no experiment running.
set -uo pipefail
cd "$(dirname "$0")/.."
GW=${GATEWAY:-http://localhost:8000}
N=${N:-20}

time_critical() {   # prints the median end-to-end time (ms) of N critical requests
  for i in $(seq 1 "$N"); do
    curl -s -o /dev/null -w '%{time_total}\n' -X POST "$GW/vitals" -H 'Content-Type: application/json' \
      -d "{\"requestId\":\"chk-$1-$i\",\"patientId\":\"p00$i\",\"cls\":\"critical\",\"hr\":142,\"spo2\":88}"
  done | sort -n | awk '{a[NR]=$1} END {printf "%.0f ms (median of %d)\n", a[int((NR+1)/2)]*1000, NR}'
}

apply_fault() {     # $1 = yaml file, $2 = run id
  sed -e "s/\${RUN_ID}/$2/g" -e 's/\${FAULT_DURATION}/300s/g' "$1" | kubectl apply -f -
}

echo "== Baseline (no fault)"
echo -n "critical requests: "; time_critical base

echo; echo "== Latency fault (+200 ms Triage -> Alert)"
apply_fault chaos/latency.yaml check2
sleep 15
echo -n "critical requests: "; time_critical lat
kubectl -n apm get networkchaos latency-check2 -o jsonpath='{range .status.conditions[*]}{.type}={.status}{"  "}{end}{"\n"}'
kubectl -n apm describe networkchaos latency-check2 | sed -n '/Events:/,$p' | tail -8
kubectl -n apm delete networkchaos latency-check2 --wait=true >/dev/null

echo; echo "== CPU fault (90% on Alert)"
apply_fault chaos/cpu-stress.yaml check2
sleep 20
echo -n "critical requests: "; time_critical cpu
kubectl -n apm top pod -l app=alert 2>/dev/null || echo "(kubectl top not available)"
kubectl -n apm get stresschaos cpu-check2 -o jsonpath='{range .status.conditions[*]}{.type}={.status}{"  "}{end}{"\n"}'
kubectl -n apm describe stresschaos cpu-check2 | sed -n '/Events:/,$p' | tail -8
kubectl -n apm delete stresschaos cpu-check2 --wait=true >/dev/null

echo; echo "== Recent chaos-daemon errors (if any)"
kubectl -n chaos-mesh logs -l app.kubernetes.io/component=chaos-daemon --tail=200 2>/dev/null \
  | grep -iE "error|fail|not found|no such" | tail -10 || true
echo; echo "Done. Faults removed."
