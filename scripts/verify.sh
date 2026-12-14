#!/usr/bin/env bash
# Runs every case from the guide in order, saves each output under outputs/,
# and exits non-zero when an expected outcome does not happen.
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p outputs
set -a; [[ -f .env ]] && source .env; set +a

fail=0
# run <name> <expected substring> <command...>
run() {
  local name=$1 expect=$2; shift 2
  local out="outputs/$name.txt"
  "$@" >"$out" 2>&1
  if grep -qF -- "$expect" "$out"; then
    printf 'PASS  %-28s %s\n' "$name" "$expect"
  else
    printf 'FAIL  %-28s expected: %s\n' "$name" "$expect"
    sed 's/^/      /' "$out" | tail -5
    fail=1
  fi
}
agent() { local pod=$1; shift; kubectl -n agents exec "$pod" -- "$@"; }
direct='import httpx; r=httpx.post("http://payments-mcp.tools.svc.cluster.local:8000/mcp", json={"jsonrpc":"2.0","id":1,"method":"tools/list"}, headers={"Accept":"application/json, text/event-stream"}, timeout=5); print("HTTP", r.status_code)'

# Wait for the gateway's Service endpoint before the first call.
for _ in $(seq 1 20); do
  agent claims-agent python -c 'import httpx; httpx.get("http://agentgateway.gateway.svc.cluster.local:3000/")' >/dev/null 2>&1 && break
  sleep 2
done

run 01-spiffeid-template   'spiffe://{{ .TrustDomain }}/ns/{{ .PodMeta.Namespace }}/sa/{{ .PodSpec.ServiceAccountName }}' \
  kubectl get clusterspiffeid spire-server-spire-default -o jsonpath='{.spec.spiffeIDTemplate}'
run 02-oidc-discovery      '"jwks_uri": "http://spire-spiffe-oidc-discovery-provider.spire-server.svc.cluster.local/keys"' \
  kubectl run "curl-$RANDOM" --rm -i --restart=Never --image=curlimages/curl -- -s \
  http://spire-spiffe-oidc-discovery-provider.spire-server.svc.cluster.local/.well-known/openid-configuration
run 03-whoami              'sub: spiffe://example.org/ns/agents/sa/settlement-agent' \
  agent settlement-agent python whoami.py
run 04-settlement-1200     '\"status\": \"executed\"' \
  agent settlement-agent python agent.py execute_payment '{"payee": "ACME Repairs", "amount": 1200}'
run 05-claims-1200         "tools/list: ['get_payment']" \
  agent claims-agent python agent.py execute_payment '{"payee": "ACME Repairs", "amount": 1200}'
run 06-settlement-60000    'execute_payment is limited to amounts between 0 and 5000' \
  agent settlement-agent python agent.py execute_payment '{"payee": "ACME Repairs", "amount": 60000}'
run 07-settlement-string   '"code":-32603' \
  agent settlement-agent python agent.py execute_payment '{"payee": "ACME Repairs", "amount": "60000"}'
run 08-no-svid             'initialize -> HTTP 401' \
  agent claims-agent python agent.py get_payment '{"payment_id": "pay_123"}' --no-svid
run 09-model-no-svid       'HTTP 401' \
  agent settlement-agent python model.py claude-haiku-4-5 --no-svid
run 10-model-not-allowed   'HTTP 404' \
  agent settlement-agent python model.py claude-opus-4-1
if [[ -n "${ANTHROPIC_API_KEY:-}" ]]; then
  run 11-model-allowed     'HTTP 200' \
    agent claims-agent python model.py claude-haiku-4-5
else
  echo "SKIP  11-model-allowed             ANTHROPIC_API_KEY is empty"
fi
kubectl -n tools delete networkpolicy payments-mcp-only-from-gateway --ignore-not-found >/dev/null
run 12-direct-before-netpol 'HTTP 400' \
  agent claims-agent python -c "$direct"
kubectl apply -f netpol.yaml >/dev/null
sleep 3
run 13-direct-after-netpol 'ConnectTimeout' \
  agent claims-agent python -c "$direct"
run 14-gateway-after-netpol '\"status\": \"executed\"' \
  agent settlement-agent python agent.py execute_payment '{"payee": "ACME Repairs", "amount": 1200}'

# Spans and metrics: give the batch exporter and one scrape interval time.
sleep 20
kubectl -n observability logs deploy/otel-collector >outputs/20-collector.txt 2>&1
for expect in \
  'mcp: authorization denied for tool: execute_payment' \
  'mcp: mcpGuardrails rejected: execute_payment is limited to amounts between 0 and 5000' \
  'Name           : tools/call execute_payment' \
  'agentgateway_requests_total'; do
  if grep -qF -- "$expect" outputs/20-collector.txt; then
    printf 'PASS  %-28s %s\n' 20-collector "$expect"
  else
    printf 'FAIL  %-28s expected: %s\n' 20-collector "$expect"; fail=1
  fi
done

exit $fail
