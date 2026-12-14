"""Calls an MCP tool through agentgateway, authenticated with this
workload's JWT-SVID. Usage: agent.py <tool> '<json arguments>' [--no-svid]"""
import json
import os
import sys

import httpx
from spiffe import WorkloadApiClient

GATEWAY = os.environ["MCP_GATEWAY_URL"]
AUDIENCE = os.environ["GATEWAY_AUDIENCE"]


def fetch_svid() -> str:
    client = WorkloadApiClient()  # reads SPIFFE_ENDPOINT_SOCKET
    try:
        svid = client.fetch_jwt_svid(audience={AUDIENCE})
        print(f"identity: {svid.spiffe_id}")
        return svid.token
    finally:
        client.close()


def rpc(http: httpx.Client, method: str, params: dict, req_id: int | None = 1):
    body = {"jsonrpc": "2.0", "method": method, "params": params}
    if req_id is not None:
        body["id"] = req_id
    return http.post(GATEWAY, json=body)


def main() -> None:
    tool, args = sys.argv[1], json.loads(sys.argv[2])
    headers = {"Accept": "application/json, text/event-stream"}
    if "--no-svid" not in sys.argv:
        headers["Authorization"] = f"Bearer {fetch_svid()}"
    with httpx.Client(headers=headers, timeout=10) as http:
        init = rpc(http, "initialize", {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "agent", "version": "1.0"},
        })
        if init.status_code != 200:
            print(f"initialize -> HTTP {init.status_code}")
            print(init.text.strip())
            return
        http.headers["Mcp-Session-Id"] = init.headers["mcp-session-id"]
        rpc(http, "notifications/initialized", {}, req_id=None)

        tools = rpc(http, "tools/list", {}, req_id=2)
        print("tools/list:", [t["name"] for t in parse(tools)["result"]["tools"]])

        resp = rpc(http, "tools/call", {"name": tool, "arguments": args}, req_id=3)
        print(f"tools/call {tool} -> HTTP {resp.status_code}")
        print(resp.text.strip())


def parse(resp: httpx.Response) -> dict:
    text = resp.text
    if resp.headers.get("content-type", "").startswith("text/event-stream"):
        text = next(l[5:] for l in text.splitlines() if l.startswith("data:"))
    return json.loads(text)


if __name__ == "__main__":
    main()
