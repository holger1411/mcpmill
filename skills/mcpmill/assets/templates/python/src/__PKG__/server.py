"""MCP server for __DISPLAY__ (unofficial).

Tools are task-level functions over `api.call(<operation id>, ...)`. Which operations a
tool may use is declared in the `tools` section of api/operations.yaml, and the guard
holds each tool to that list. stdout is the transport: never print to it.
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from . import __version__
from .auth import AuthError
from .client import ApiClient, ApiError, tool_scope
from .spec import GuardError

INSTRUCTIONS = """\
Unofficial access to the user's own __DISPLAY__ account.
Describe here, for the model: where to start, which tool answers which kind of question,
and what this server cannot do. Repeat only what the user asked for; responses can contain
personal data.
"""

# log_level WARNING: the SDK would otherwise log tool errors, which can contain account data.
mcp = MCPServer(name="__SERVICE__", version=__version__, instructions=INSTRUCTIONS, log_level="WARNING")
api = ApiClient()

# Every tool states all hints explicitly; both directories require it and the spec defaults
# are pessimistic (destructive, open world). open_world_hint is False because the tools only
# touch the user's own account at one fixed service.
READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False)

# Tools run one at a time. Requests are throttled anyway, and many session-based APIs keep
# state on the server ("the open record"), which two interleaved tools would corrupt.
_one_tool_at_a_time = threading.Lock()


def tool(name: str, *, title: str, annotations: ToolAnnotations) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a tool, unless one of its operations may not be called (for example a write the
    user has not enabled). The function's docstring becomes the tool description."""

    def decorator(function: Callable[..., Any]) -> Callable[..., Any]:
        if not api.spec.tool_available(name):
            return function

        @functools.wraps(function)
        def scoped(*args: Any, **kwargs: Any) -> Any:
            try:
                with _one_tool_at_a_time, tool_scope(name):
                    return function(*args, **kwargs)
            except (GuardError, ApiError, AuthError) as error:
                # Anticipated failures reach the model with their message. Anything else is a
                # crash: the SDK then withholds the text, which may contain account data.
                raise ToolError(str(error)) from error

        mcp.tool(name=name, title=title, annotations=annotations)(scoped)
        return function

    return decorator


# --- tools -------------------------------------------------------------------
#
# @tool("list_items", title="List items", annotations=READ)
# def list_items(limit: int = 20) -> dict[str, Any]:
#     """List the items in the user's __DISPLAY__ account, newest first."""
#     return {"items": api.call("list_items", query={"limit": limit})}


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
