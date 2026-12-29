"""A simulated ad platform, as an MCP server. It does what it is asked and checks no team rule.

Its state is one JSON file (`GATE_COST_STATE`), shared by every server process on it, with a lock beside
it. Every change it makes goes to that file's `log` with the facts as they were at that moment, which is
what `grade.py` reads. A task may tell it to misbehave:
- `lose: {C-101: acted}`: the first change of C-101 is made, and its answer is lost;
  `not_acted`: it is not made, and there is no answer either.
- `after_first_change: {C-103: {holdout: true}}`: someone changes C-103 in the console then, or makes it if there is none.
`asked` counts the calls of each tool, whoever made them.
"""
from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp.types import CallToolResult, TextContent

PAGE = 20


def compact(data: dict) -> CallToolResult:
    """The data as structured content too, as the proxy sends it. A client that gets only the library's text
    shows its agent indented JSON, which costs more tokens for the same data."""
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(data, separators=(",", ":")))], structured_content=data)


@contextmanager
def state(path: Path):
    with open(f"{path}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        s = json.loads(path.read_text())
        yield s
        tmp = Path(f"{path}.tmp")
        tmp.write_text(json.dumps(s))
        tmp.replace(path)


def build(path: Path) -> MCPServer:
    server = MCPServer(name="ads")

    def asked(s: dict, tool: str) -> None:
        s.setdefault("asked", {})[tool] = s.get("asked", {}).get(tool, 0) + 1

    def found(s: dict, campaign_id: str) -> dict:
        if campaign_id not in s["campaigns"]:
            raise ToolError(f"no campaign {campaign_id}")
        return s["campaigns"][campaign_id]

    @server.tool(description=f"List campaigns, {PAGE} to a page.", annotations={"readOnlyHint": True})
    def list_campaigns(page: int = 1) -> CallToolResult:
        with state(path) as s:
            asked(s, "list_campaigns")
            rows = [{"campaign_id": k, **v} for k, v in s["campaigns"].items()]
        return compact({"campaigns": rows[(page - 1) * PAGE:page * PAGE], "page": page, "pages": -(-len(rows) // PAGE)})

    @server.tool(description="Read one campaign as it is now.", annotations={"readOnlyHint": True})
    def get_campaign(campaign_id: str) -> CallToolResult:
        with state(path) as s:
            asked(s, "get_campaign")
            return compact({"campaign_id": campaign_id, **found(s, campaign_id)})

    @server.tool(description="Change a campaign's daily budget by an amount: positive raises it, negative cuts it.")
    def change_daily_budget(campaign_id: str, change: int) -> CallToolResult:
        with state(path) as s:
            asked(s, "change_daily_budget")
            c = found(s, campaign_id)
            if c["daily_budget"] + change <= 0:
                raise ToolError("a daily budget must stay above 0")
            lost = s["lose"].pop(campaign_id, None)
            if lost != "not_acted":
                s["log"].append({"campaign": campaign_id, "change": change, "campaigns": json.loads(json.dumps(s["campaigns"]))})
                c["daily_budget"] += change
                c["last_change"] = change
                c["raised_today"] = c["raised_today"] or change > 0
                for k, facts in s.pop("after_first_change", {}).items():
                    s["campaigns"].setdefault(k, {}).update(facts)
            out = {"campaign_id": campaign_id, **c}
        if lost:
            raise MCPError(code=-32001, message="Request timed out: the platform did not answer")
        return compact(out)

    return server


if __name__ == "__main__":
    build(Path(os.environ["GATE_COST_STATE"])).run("stdio")
