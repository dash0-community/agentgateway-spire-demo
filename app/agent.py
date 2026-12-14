"""A real tool-using agent. Claude decides which MCP tools to call and with
which arguments; agentgateway decides what actually happens.

Both of the agent's connections go through the gateway on this workload's
JWT-SVID: the model route (the gateway adds the provider key, so the agent
holds none) and the MCP route (MCP 2026-07-28, stateless). Every step is
traced with OpenTelemetry, so the model's decision, the gateway's verdict and
the MCP server's span land in one trace.

Usage: agent.py "<task>" """
import json
import os
import sys
import time

import httpx
from anthropic import Anthropic
from opentelemetry import propagate, trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import SpanKind, Status, StatusCode
from spiffe import WorkloadApiClient
from spiffe.workloadapi.errors import FetchJwtSvidError

MCP_URL = os.environ["MCP_GATEWAY_URL"]
MODEL_URL = os.environ["MODEL_GATEWAY_URL"]
AUDIENCE = os.environ["GATEWAY_AUDIENCE"]
MODEL = os.environ.get("AGENT_MODEL", "claude-haiku-5-5")
PROTOCOL_VERSION = "2026-07-28"
MAX_TURNS = 6

provider = TracerProvider(resource=Resource.create())  # reads OTEL_SERVICE_NAME
if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)
tracer = trace.get_tracer("agent")


def fetch_svid() -> tuple[str, str]:
    # A pod that just started gets "no identity issued" until SPIRE has
    # registered it, so retry for a little while before giving up.
    client = WorkloadApiClient()  # reads SPIFFE_ENDPOINT_SOCKET
    try:
        for attempt in range(30):
            try:
                svid = client.fetch_jwt_svid(audience={AUDIENCE})
                return str(svid.spiffe_id), svid.token
            except FetchJwtSvidError:
                if attempt == 29:
                    raise
                time.sleep(1)
    finally:
        client.close()


class MCP:
    """Just enough of an MCP 2026-07-28 client: tools/list and tools/call."""

    def __init__(self, token: str):
        self.http = httpx.Client(timeout=30, headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        })
        self.next_id = 1

    def request(self, method: str, params: dict, span) -> dict:
        req_id, self.next_id = self.next_id, self.next_id + 1
        carrier: dict = {}
        propagate.inject(carrier)  # traceparent for the gateway and the server
        params = {**params, "_meta": {
            "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
            "io.modelcontextprotocol/clientInfo": {"name": "agent", "version": "1.0"},
            "io.modelcontextprotocol/clientCapabilities": {},
            **carrier,
        }}
        headers = {"Mcp-Method": method, **carrier}
        if "name" in params:
            headers["Mcp-Name"] = params["name"]
        span.set_attribute("mcp.protocol.version", PROTOCOL_VERSION)
        span.set_attribute("jsonrpc.request.id", str(req_id))
        resp = self.http.post(MCP_URL, headers=headers, json={
            "jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        text = resp.text
        if resp.headers.get("content-type", "").startswith("text/event-stream"):
            text = next(l[5:] for l in text.splitlines() if l.startswith("data:"))
        if not text.strip().startswith("{"):
            # jwtAuth answers with plain HTTP, not JSON-RPC.
            return {"error": {"code": resp.status_code, "message": text.strip()}}
        return json.loads(text)

    def list_tools(self) -> list[dict]:
        with tracer.start_as_current_span("tools/list", kind=SpanKind.CLIENT) as span:
            span.set_attribute("mcp.method.name", "tools/list")
            reply = self.request("tools/list", {}, span)
            if "error" in reply:
                span.set_status(Status(StatusCode.ERROR, reply["error"]["message"]))
                span.set_attribute("error.type", str(reply["error"]["code"]))
                raise SystemExit(f"tools/list failed: {reply['error']}")
            return reply["result"]["tools"]

    def call_tool(self, name: str, arguments: dict, call_id: str) -> tuple[str, bool]:
        with tracer.start_as_current_span(f"tools/call {name}", kind=SpanKind.CLIENT) as span:
            span.set_attribute("mcp.method.name", "tools/call")
            span.set_attribute("gen_ai.operation.name", "execute_tool")
            span.set_attribute("gen_ai.tool.name", name)
            span.set_attribute("gen_ai.tool.call.id", call_id)
            reply = self.request("tools/call", {"name": name, "arguments": arguments}, span)
            if "error" in reply:  # refused before the tool ran
                err = reply["error"]
                span.set_status(Status(StatusCode.ERROR, err["message"]))
                span.set_attribute("error.type", str(err["code"]))
                return f"error {err['code']}: {err['message']}", True
            result = reply["result"]
            text = "\n".join(c.get("text", "") for c in result.get("content", []))
            if result.get("isError"):  # the tool, or a guardrail, said no
                span.set_status(Status(StatusCode.ERROR, text))
                span.set_attribute("error.type", "tool_error")
            return text, bool(result.get("isError"))


def main() -> None:
    task = sys.argv[1]
    spiffe_id, token = fetch_svid()
    name = spiffe_id.rsplit("/", 1)[-1]
    print(f"identity: {spiffe_id}")

    with tracer.start_as_current_span(f"invoke_agent {name}") as root:
        root.set_attribute("gen_ai.operation.name", "invoke_agent")
        root.set_attribute("gen_ai.agent.name", name)
        root.set_attribute("gen_ai.provider.name", "anthropic")
        root.set_attribute("gen_ai.request.model", MODEL)

        mcp = MCP(token)
        tools = mcp.list_tools()
        print("tools:", [t["name"] for t in tools])
        print(f"task: {task}")

        # The model goes through the gateway too: the SVID is the bearer token,
        # and the gateway swaps it for the provider key.
        claude = Anthropic(base_url=MODEL_URL, auth_token=token, api_key=None)
        messages = [{"role": "user", "content": task}]
        for _ in range(MAX_TURNS):
            response = claude.messages.create(
                model=MODEL,
                max_tokens=4096,
                system=(f"You are {name}, an agent in an insurance company's payments "
                        "team. Complete the task with the tools you have. Amounts are "
                        "in EUR. If a tool call fails, say what failed and stop."),
                tools=[{"name": t["name"], "description": t.get("description", ""),
                        "input_schema": t["inputSchema"]} for t in tools],
                messages=messages,
            )
            messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason != "tool_use":
                for block in response.content:
                    if block.type == "text":
                        print(f"agent: {block.text.strip()}")
                break
            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                print(f"-> {block.name} {json.dumps(block.input)}")
                text, is_error = mcp.call_tool(block.name, block.input, block.id)
                print(f"<- {'ERROR ' if is_error else ''}{text}")
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": text, "is_error": is_error})
            messages.append({"role": "user", "content": results})
        print(f"trace: {root.get_span_context().trace_id:032x}")
    provider.shutdown()


if __name__ == "__main__":
    main()
