"""Read-only probe used by MCPMill's live verifier (scripts/verify_live.py).

Reads one JSON request per line on stdin and answers with one JSON line on stdout:

    in   {"operation": "list_items", "path": {}, "query": {}, "extract": ["/0/id"]}
    out  {"operation": "list_items", "ok": true, "status": 200, "shape": {...}, "extracted": {"/0/id": 17}}
    out  {"operation": "list_items", "ok": false, "kind": "auth", "error": "..."}

The shape contains field names and types only, never values. `extracted` hands single
scalar values (ids) to the verifier so it can call dependent operations; the verifier does
not print them. Requests go through the same guard, throttle and auth as the server, and
the guard refuses anything that is not a read.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from .auth import AuthError
from .client import ApiClient, ApiError
from .spec import GuardError

SAMPLE = 50


def shape(value: Any) -> dict[str, Any]:
    if value is None:
        return {"types": ["null"]}
    if isinstance(value, bool):
        return {"types": ["boolean"]}
    if isinstance(value, int):
        return {"types": ["integer"]}
    if isinstance(value, float):
        return {"types": ["number"]}
    if isinstance(value, str):
        return {"types": ["string"]}
    if isinstance(value, list):
        items: dict[str, Any] | None = None
        for item in value[:SAMPLE]:
            items = shape(item) if items is None else merge(items, shape(item))
        return {"types": ["array"], "items": items}
    return {"types": ["object"], "keys": {str(key): shape(item) for key, item in value.items()}}


def merge(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"types": sorted(set(a["types"]) | set(b["types"]))}
    if "keys" in a and "keys" in b:
        keys = {}
        for key in a["keys"].keys() | b["keys"].keys():
            if key in a["keys"] and key in b["keys"]:
                keys[key] = merge(a["keys"][key], b["keys"][key])
            else:
                keys[key] = {**(a["keys"].get(key) or b["keys"][key]), "optional": True}
        out["keys"] = keys
    elif "keys" in a or "keys" in b:
        out["keys"] = a.get("keys") or b.get("keys")
    if a.get("items") and b.get("items"):
        out["items"] = merge(a["items"], b["items"])
    elif a.get("items") or b.get("items"):
        out["items"] = a.get("items") or b.get("items")
    if a.get("optional") or b.get("optional"):
        out["optional"] = True
    return out


def pointer(data: Any, path: str) -> Any:
    """Resolve an RFC 6901 JSON pointer; return None if it leads nowhere or to a non-scalar."""
    current = data
    for token in path.split("/")[1:] if path else []:
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list) and token.isdigit() and int(token) < len(current):
            current = current[int(token)]
        elif isinstance(current, dict) and token in current:
            current = current[token]
        else:
            return None
    return current if isinstance(current, (str, int, float)) and not isinstance(current, bool) else None


def main() -> None:
    client = ApiClient()
    for line in sys.stdin:
        if not line.strip():
            continue
        request = json.loads(line)
        reply: dict[str, Any] = {"operation": request.get("operation")}
        try:
            _, status, data = client.execute(
                request["operation"], path=request.get("path") or {}, query=request.get("query") or {}, probe=True
            )
            reply.update(
                ok=True,
                status=status,
                shape=shape(data),
                extracted={p: pointer(data, p) for p in request.get("extract") or []},
            )
        except GuardError as error:
            reply.update(ok=False, kind="guard", error=str(error))
        except AuthError as error:
            reply.update(ok=False, kind="auth", error=str(error))
        except ApiError as error:
            reply.update(ok=False, kind=error.kind, status=error.status, error=str(error))
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
