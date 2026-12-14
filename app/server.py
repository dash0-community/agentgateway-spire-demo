"""A tiny payments MCP server with two tools. It has no auth of its own:
the gateway in front of it decides who may call what."""
from mcp.server.mcpserver import MCPServer

server = MCPServer(name="payments")


@server.tool()
def get_payment(payment_id: str) -> dict:
    """Look up a payment by ID."""
    return {"payment_id": payment_id, "status": "settled", "amount": 1200}


@server.tool()
def execute_payment(payee: str, amount: float) -> dict:
    """Send money to a payee. Amounts are in EUR."""
    return {"payee": payee, "amount": amount, "status": "executed"}


if __name__ == "__main__":
    server.run("streamable-http", host="0.0.0.0", port=8000, json_response=True)
