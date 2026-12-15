#!/usr/bin/env bash
# Runs the guide's setup steps in order: cluster, collector, SPIRE, image,
# workloads, gateway. Each step matches a section of the guide.
set -euo pipefail
cd "$(dirname "$0")/.."

CLUSTER=cc-mcpguard
SPIRE_CRDS_CHART_VERSION=0.6.1
SPIRE_CHART_VERSION=0.31.1
IMAGE=localhost/mcpguard-demo:0.1
# Docker or Podman. kind picks Podman on its own when there is no docker.
BUILD=$(command -v docker >/dev/null && echo docker || echo podman)

[[ -f .env ]] || { echo "Missing .env: cp .env.template .env" >&2; exit 1; }
set -a; source .env; set +a
: "${ANTHROPIC_API_KEY:=}"

step() { printf '\n==> %s\n' "$*"; }

step "Create the cluster"
kind get clusters | grep -qx "$CLUSTER" || kind create cluster --name "$CLUSTER"
kubectl config use-context "kind-$CLUSTER" >/dev/null

step "Deploy the collector"
kubectl apply -f collector.yaml
if [[ -n "${DASH0_AUTH_TOKEN:-}" ]]; then
  step "Add the Dash0 exporter"
  kubectl -n observability create secret generic dash0 \
    --from-literal=DASH0_AUTH_TOKEN="$DASH0_AUTH_TOKEN" \
    --from-literal=DASH0_DATASET="${DASH0_DATASET:-default}" \
    --from-literal=DASH0_ENDPOINT_OTLP_GRPC="$DASH0_ENDPOINT_OTLP_GRPC" \
    --dry-run=client -o yaml | kubectl apply -f -
  kubectl apply -f collector-dash0.yaml
fi
kubectl -n observability rollout status deploy/otel-collector --timeout=120s

step "Install SPIRE"
helm repo add spiffe https://spiffe.github.io/helm-charts-hardened/ >/dev/null 2>&1 || true
helm repo update spiffe >/dev/null
helm upgrade --install spire-crds spiffe/spire-crds --version "$SPIRE_CRDS_CHART_VERSION" \
  -n spire-server --create-namespace --wait
helm upgrade --install spire spiffe/spire --version "$SPIRE_CHART_VERSION" \
  -n spire-server -f spire-values.yaml --wait --timeout 10m

step "Build the MCP server and agent image"
"$BUILD" build -t "$IMAGE" app
if [[ "$BUILD" == docker ]]; then
  kind load docker-image --name "$CLUSTER" "$IMAGE"
else
  # kind load docker-image runs docker save, so hand Podman's image over as an archive.
  podman save -o "${TMPDIR:-/tmp}/mcpguard-demo.tar" "$IMAGE"
  kind load image-archive --name "$CLUSTER" "${TMPDIR:-/tmp}/mcpguard-demo.tar"
  rm -f "${TMPDIR:-/tmp}/mcpguard-demo.tar"
fi

step "Deploy the MCP server and two agents"
kubectl apply -f workloads.yaml
kubectl -n tools rollout status deploy/payments-mcp --timeout=120s
kubectl -n agents wait --for=condition=Ready pod --all --timeout=120s

step "Deploy agentgateway"
kubectl create namespace gateway --dry-run=client -o yaml | kubectl apply -f -
kubectl -n gateway create secret generic model-api-key \
  --from-literal=ANTHROPIC_API_KEY="$ANTHROPIC_API_KEY" \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n gateway create configmap agentgateway-config --from-file=config.yaml \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f gateway.yaml
kubectl -n gateway rollout restart deploy/agentgateway >/dev/null
kubectl -n gateway rollout status deploy/agentgateway --timeout=90s

step "Done. Run scripts/verify.sh"
