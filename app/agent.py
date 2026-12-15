"""A tool-using agent built with Strands Agents. Claude decides which MCP
tools to call and with which arguments; agentgateway decides what actually
happens.

Both of the agent's connections go through the gateway on this workload's
JWT-SVID: the model route (the gateway adds the provider key, so the agent
holds none) and the MCP route (MCP 2026-07-28). Strands traces the agent with
OpenTelemetry and passes the trace context on, so the model's decision, the
gateway's verdict and the MCP server's span land in one trace.

Usage: agent.py "<task>"

Set CONVERSATION_ID to group several runs, such as every run for one claim,
into one conversation. Without it, each run is a conversation of its own."""
import json
import os
import sys
import time
import uuid

import httpx
import httpx2
from opentelemetry import propagate, trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from spiffe import WorkloadApiClient
from spiffe.workloadapi.errors import FetchJwtSvidError
from strands import Agent
from strands.hooks import AfterToolCallEvent, BeforeModelCallEvent
from strands.models.anthropic import AnthropicModel
from strands.tools.mcp import MCPClient

MCP_URL = os.environ["MCP_GATEWAY_URL"]
MODEL_URL = os.environ["MODEL_GATEWAY_URL"]
AUDIENCE = os.environ["GATEWAY_AUDIENCE"]
MODEL = os.environ.get("AGENT_MODEL", "claude-haiku-5-5")

# Strands and the Anthropic SDK both use the global tracer provider. The
# collector in this setup takes OTLP over gRPC.
provider = TracerProvider(resource=Resource.create())  # reads OTEL_SERVICE_NAME
if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)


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


class SvidAuth(httpx.Auth):
    """Sends a fresh JWT-SVID with every request. SVIDs expire, so a
    long-running agent can't set the header once and forget it.

    It also adds the W3C traceparent header. The MCP SDK puts the trace
    context in the request's _meta, as the MCP semantic conventions say, but
    agentgateway v1.8.1 reads it from the HTTP header."""

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {fetch_svid()[1]}"
        propagate.inject(request.headers)
        yield request


class ModelSvidAuth(httpx2.Auth):
    """The same fresh SVID per request for the model client. The Anthropic
    SDK 2.x is built on httpx2 and propagates the trace context itself."""

    def auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {fetch_svid()[1]}"
        yield request


def show_tool_call(event: AfterToolCallEvent) -> None:
    print(f"-> {event.tool_use['name']} {json.dumps(event.tool_use['input'])}")
    result = event.result
    if isinstance(result, Exception):
        print(f"<- ERROR {result}")
        return
    text = "\n".join(c.get("text", "") for c in result.get("content", []))
    print(f"<- {'ERROR ' if result.get('status') == 'error' else ''}{text}")


trace_id = None


def remember_trace(event: BeforeModelCallEvent) -> None:
    global trace_id
    trace_id = trace_id or trace.get_current_span().get_span_context().trace_id


def main() -> None:
    task = sys.argv[1]
    spiffe_id, token = fetch_svid()
    name = spiffe_id.rsplit("/", 1)[-1]
    conversation_id = os.environ.get("CONVERSATION_ID") or uuid.uuid4().hex
    print(f"identity: {spiffe_id}")
    print(f"conversation: {conversation_id}")

    # The model goes through the gateway: the SVID is the bearer token, and
    # the gateway swaps it for the provider key. ModelSvidAuth replaces the
    # token on every request, so a long run never sends an expired SVID.
    model = AnthropicModel(
        model_id=MODEL,
        max_tokens=4096,
        client_args={"base_url": MODEL_URL, "auth_token": token, "api_key": None,
                     "http_client": httpx2.AsyncClient(auth=ModelSvidAuth())},
    )
    # The tools come from the MCP server, through the gateway. Only the tools
    # the gateway lets this identity see end up in the agent.
    payments = MCPClient(url=MCP_URL, auth_provider=SvidAuth())

    with payments:
        tools = payments.list_tools_sync()
        print("tools:", [t.tool_name for t in tools])
        print(f"task: {task}")
        agent = Agent(
            name=name,
            model=model,
            tools=tools,
            system_prompt=(f"You are {name}, an agent in an insurance company's payments "
                           "team. Complete the task with the tools you have. Amounts are "
                           "in EUR. If a tool call fails, say what failed and stop."),
            callback_handler=None,  # print tool calls and the answer ourselves
            # Strands sets no conversation ID itself. On the invoke_agent span,
            # it puts the model calls and tool calls below it in the conversation.
            trace_attributes={"gen_ai.conversation.id": conversation_id},
        )
        agent.hooks.add_callback(AfterToolCallEvent, show_tool_call)
        agent.hooks.add_callback(BeforeModelCallEvent, remember_trace)
        result = agent(task)

    print(f"agent: {str(result).strip()}")
    print(f"trace: {trace_id:032x}")
    provider.shutdown()


if __name__ == "__main__":
    main()
