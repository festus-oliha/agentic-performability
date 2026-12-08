#!/usr/bin/env bash
# Creates the kind cluster and installs everything the testbed needs.
# Run from the repository root:  bash scripts/setup-cluster.sh
# Requires: docker, kind, kubectl, helm (see README "Prerequisites").
set -euo pipefail

CLUSTER=apm
IMAGE=apm-service:0.2.0
CHAOS_MESH_VERSION=2.6.3
METRICS_SERVER_VERSION=v0.7.2

need() { command -v "$1" >/dev/null 2>&1 || { echo "ERROR: '$1' is not installed. See README."; exit 1; }; }
for t in docker kind kubectl helm; do need "$t"; done

echo "==> 1/6 Creating kind cluster '$CLUSTER' (skipped if it exists)"
if ! kind get clusters | grep -qx "$CLUSTER"; then
  kind create cluster --config k8s/kind-config.yaml
fi
kubectl config use-context "kind-$CLUSTER"

echo "==> 2/6 Installing metrics-server (needed by the HorizontalPodAutoscaler)"
kubectl apply -f "https://github.com/kubernetes-sigs/metrics-server/releases/download/${METRICS_SERVER_VERSION}/components.yaml"
# kind's kubelet uses self-signed certificates
kubectl -n kube-system patch deployment metrics-server --type=json \
  -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]' || true

echo "==> 3/6 Installing Chaos Mesh ${CHAOS_MESH_VERSION}"
helm repo add chaos-mesh https://charts.chaos-mesh.org >/dev/null 2>&1 || true
helm repo update >/dev/null
helm upgrade --install chaos-mesh chaos-mesh/chaos-mesh \
  --namespace chaos-mesh --create-namespace --version "$CHAOS_MESH_VERSION" \
  --set chaosDaemon.runtime=containerd \
  --set chaosDaemon.socketPath=/run/containerd/containerd.sock \
  --set dashboard.create=false

echo "==> 4/6 Building the service image (first build downloads Maven dependencies; takes a few minutes)"
docker build -t "$IMAGE" services/apm-service

echo "==> 5/6 Loading the image into the cluster"
kind load docker-image "$IMAGE" --name "$CLUSTER"

echo "==> Preloading third-party images (avoids slow pulls inside the cluster)"
for img in postgres:16-alpine kong:3.5 prom/prometheus:v2.54.1; do
  docker pull "$img"
done
kind load docker-image postgres:16-alpine kong:3.5 prom/prometheus:v2.54.1 --name "$CLUSTER"

echo "==> 6/6 Deploying the application, Kong and Prometheus"
kubectl apply -k k8s/base
kubectl -n apm rollout status deploy/postgres --timeout=180s
for d in notification alert triage ingest kong prometheus; do
  kubectl -n apm rollout status "deploy/$d" --timeout=300s
done

echo
echo "Testbed is up."
echo "  Gateway:    http://localhost:8000/vitals"
echo "  Prometheus: http://localhost:9090"
echo "Smoke test:   bash scripts/smoke-test.sh"
