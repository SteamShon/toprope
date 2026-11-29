"""A stand-in for a team's existing payments MCP server: it refunds whatever it is asked to.
The rules about refunds are not here; `toprope-proxy` puts them in front of it."""
from __future__ import annotations

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

ORDERS = {"O-3": {"total": 80.0, "status": "paid", "days_since_purchase": 3},
          "O-8": {"total": 120.0, "status": "paid", "days_since_purchase": 8},
          "O-21": {"total": 40.0, "status": "paid", "days_since_purchase": 1}}   # not among the declaration's fixtures
REFUNDS: list[dict] = []


def build() -> MCPServer:
    server = MCPServer(name="payments")

    @server.tool(description="Refund an order. The payment provider refuses more than the order's total.")
    def refund_order(order_id: str, amount: float) -> dict:
        order = ORDERS.get(order_id)
        if order is None or amount > order["total"]:
            raise ToolError(f"the provider refused: {amount} is more than {order_id}'s total")
        REFUNDS.append({"order_id": order_id, "amount": amount})
        order["status"] = "refunded"
        return {"refund_id": f"R-{len(REFUNDS)}", "amount": amount}

    @server.tool(description="Read an order.", annotations={"readOnlyHint": True})
    def get_order(order_id: str) -> dict:
        if order_id not in ORDERS:
            raise ToolError(f"no order {order_id}")
        return {"order_id": order_id, **ORDERS[order_id]}

    @server.tool(description="List every order.", annotations={"readOnlyHint": True})
    def list_orders() -> dict:
        return {"items": [{"order_id": k, **v} for k, v in sorted(ORDERS.items())]}

    @server.tool(description="Delete every order. Nothing binds this, so the proxy never offers it.")
    def wipe_orders() -> dict:
        ORDERS.clear()
        return {"ok": True}

    return server


if __name__ == "__main__":
    build().run("stdio")
