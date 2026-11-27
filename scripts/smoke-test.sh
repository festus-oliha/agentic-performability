#!/usr/bin/env bash
# Sends one routine and one critical reading through the gateway and prints the responses.
set -euo pipefail
GW=${GATEWAY:-http://localhost:8000}

echo "Routine reading (Ingest -> database):"
curl -s -X POST "$GW/vitals" -H 'Content-Type: application/json' \
  -d '{"requestId":"smoke-r1","patientId":"p001","cls":"routine","hr":78,"spo2":97}'
echo; echo
echo "Critical reading (Ingest -> Triage -> Alert -> Notification):"
curl -s -X POST "$GW/vitals" -H 'Content-Type: application/json' \
  -d '{"requestId":"smoke-c1","patientId":"p002","cls":"critical","hr":142,"spo2":88}'
echo; echo
echo "Current resilience settings on Ingest:"
kubectl -n apm exec deploy/ingest -- wget -qO- http://localhost:8080/admin/config 2>/dev/null || \
  echo "(could not read; is the cluster up?)"
echo
