"""Sends one Anthropic Messages request through agentgateway's model
route, authenticated with this workload's JWT-SVID. The agent holds no
provider API key. Usage: model.py <model> [--no-svid]"""
import os
import sys

import httpx
from spiffe import WorkloadApiClient

MODELS_URL = os.environ["MODEL_GATEWAY_URL"]
AUDIENCE = os.environ["GATEWAY_AUDIENCE"]


def fetch_svid() -> str:
    client = WorkloadApiClient()
    try:
        return client.fetch_jwt_svid(audience={AUDIENCE}).token
    finally:
        client.close()


model = sys.argv[1]
headers = {"anthropic-version": "2023-06-01"}
if "--no-svid" not in sys.argv:
    headers["Authorization"] = f"Bearer {fetch_svid()}"

resp = httpx.post(
    f"{MODELS_URL}/v1/messages",
    headers=headers,
    json={
        "model": model,
        "max_tokens": 20,
        "messages": [{"role": "user", "content": "Reply with the word: ready"}],
    },
    timeout=30,
)
print(f"HTTP {resp.status_code}")
print(resp.text.strip())
