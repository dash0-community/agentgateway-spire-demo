"""Calls an MCP tool through agentgateway, authenticated with this
workload's JWT-SVID. Speaks MCP 2026-07-28, which is stateless: no
initialize handshake and no session, so every request stands on its own.
Usage: mcp_call.py <tool> '<json arguments>' [--no-svid]"""
import json
import os
import sys

import httpx
from spiffe import WorkloadApiClient

GATEWAY = os.environ["MCP_GATEWAY_URL"]
AUDIENCE = os.environ["GATEWAY_AUDIENCE"]
PROTOCOL_VERSION = "2026-07-28"


def fetch_svid() -> str:
    client = WorkloadApiClient()  # reads SPIFFE_ENDPOINT_SOCKET
    try:
        svid = client.fetch_jwt_svid(audience={AUDIENCE})
        print(f"identity: {svid.spiffe_id}")
        return svid.token
    finally:
        client.close()


def rpc(http: httpx.Client, req_id: int, method: str, params: dict) -> httpx.Response:
    # Each request carries its protocol version and client details in _meta,
    # and repeats the method and tool name as headers a gateway can read.
    params = {**params, "_meta": {
        "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
        "io.modelcontextprotocol/clientInfo": {"name": "agent", "version": "1.0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }}
    headers = {"Mcp-Method": method}
    if "name" in params:
        headers["Mcp-Name"] = params["name"]
    body = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
    return http.post(GATEWAY, json=body, headers=headers)


def parse(resp: httpx.Response) -> dict:
    text = resp.text
    if resp.headers.get("content-type", "").startswith("text/event-stream"):
        text = next(l[5:] for l in text.splitlines() if l.startswith("data:"))
    return json.loads(text)


def main() -> None:
    tool, args = sys.argv[1], json.loads(sys.argv[2])
    headers = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": PROTOCOL_VERSION,
    }
    if "--no-svid" not in sys.argv:
        headers["Authorization"] = f"Bearer {fetch_svid()}"
    with httpx.Client(headers=headers, timeout=10) as http:
        tools = rpc(http, 1, "tools/list", {})
        if tools.status_code != 200:
            print(f"tools/list -> HTTP {tools.status_code}")
            print(tools.text.strip())
            return
        print("tools/list:", [t["name"] for t in parse(tools)["result"]["tools"]])

        resp = rpc(http, 2, "tools/call", {"name": tool, "arguments": args})
        print(f"tools/call {tool} -> HTTP {resp.status_code}")
        print(resp.text.strip())


if __name__ == "__main__":
    main()
