"""The MCP endpoint at /mcp (Streamable HTTP), for AI agents.

litestar-mcp turns the routes marked `mcp_tool=...` (all in `routes/agent.py`) into MCP tools
and runs each call through Litestar's own pipeline. The endpoint itself needs a personal
access token too, so an agent without one can't even list the tools, and the rate limit
counts each JSON-RPC request once.
"""

from __future__ import annotations

import logging
import warnings

# litestar-mcp 0.23's optional CLI subclasses click.MultiCommand, which Click 8.2 deprecates;
# that fires on import and would fail the test run (`-W error::DeprecationWarning`).
with warnings.catch_warnings():
    warnings.filterwarnings("ignore", "'MultiCommand' is deprecated", DeprecationWarning)
    from litestar_mcp import LitestarMCP, MCPConfig

from .config import SITE_NAME
from .routes.agent import require_token

INSTRUCTIONS = (
    f"{SITE_NAME} is a shared library of special days. An event is one named observance on a"
    " day of the year with one key emoji; a calendar collects events. Use search_events to find"
    " events, get_event for one event's fields, list_calendars and list_calendar_events to read"
    " calendars. To contribute, use propose_translation (one event or calendar into one"
    " language) and propose_event (a new library event; search first). Proposals wait for"
    " review unless the token is trusted; list_my_proposals shows how they were decided."
    " To translate a whole calendar, page through list_calendar_events with missing=<lang>."
)

# litestar-mcp 0.23 walks a Router's `route_handlers` and its `routes`, so it registers every
# tool twice (the second, router-owned copy wins, which is the one with the guards) and warns
# about each. Nothing is wrong; keep the startup log quiet.
logging.getLogger("litestar_mcp.mcp.registry").setLevel(logging.ERROR)

plugin = LitestarMCP(
    MCPConfig(
        base_path="/mcp",
        name=SITE_NAME,
        instructions=INSTRUCTIONS,
        guards=[require_token],
    )
)
