"""The only module that talks to the network.

Every request names a documented operation and is checked by `Spec` first. Requests run
one at a time with a minimum gap, and responses have a size limit, so a busy model cannot
hammer the user's account or flood its own context.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import re
import threading
import time
from collections.abc import Iterator, Mapping
from typing import Any
from urllib.parse import quote

import httpx

from . import auth, config
from .session import SessionStore
from .spec import GuardError, Spec, load_spec

MASK = "[masked]"
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_CHALLENGE = re.compile(r"captcha|challenge|cf-chl|are you a robot|access denied", re.IGNORECASE)

_current_tool: contextvars.ContextVar[str | None] = contextvars.ContextVar("mcpmill_tool", default=None)


@contextlib.contextmanager
def tool_scope(name: str) -> Iterator[None]:
    """Mark the calls made inside as belonging to one tool, so the guard can hold it to its operations."""
    token = _current_tool.set(name)
    try:
        yield
    finally:
        _current_tool.reset(token)


class ApiError(Exception):
    """The upstream API refused or failed. `kind` is one of: api, auth, rate_limit, challenge, too_large."""

    def __init__(self, message: str, *, kind: str = "api", status: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status


def mask(data: Any, names: list[str]) -> Any:
    """Replace the values of sensitive fields, wherever they occur in the response."""
    if not names:
        return data
    if isinstance(data, dict):
        return {k: (MASK if k in names and v is not None else mask(v, names)) for k, v in data.items()}
    if isinstance(data, list):
        return [mask(item, names) for item in data]
    return data


class ApiClient:
    def __init__(
        self,
        spec: Spec | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.spec = spec or load_spec()
        limits = self.spec.limits
        self._min_interval = float(limits.get("min_interval_seconds", 1.0))
        self._max_bytes = int(limits.get("max_response_bytes", 2_000_000))
        session = self.spec.auth.get("session") or {}
        self._hosts = {httpx.URL(self.spec.base_url).host, *(session.get("login_hosts") or [])}
        self._http = httpx.Client(
            timeout=float(limits.get("timeout_seconds", 30)),
            transport=transport,
            follow_redirects=False,
            event_hooks={"request": [self._check_host]},
        )
        self._session = None
        if self.spec.auth["pattern"] == "session":
            self._session = SessionStore(self._http, self.spec.base_url, self._hosts)
        self._env = env
        self._lock = threading.RLock()
        self._next_allowed = 0.0
        self._cooldown_until = 0.0

    def call(
        self,
        operation_id: str,
        *,
        path: Mapping[str, Any] | None = None,
        query: Mapping[str, Any] | None = None,
        body: Any = None,
        variables: Mapping[str, Any] | None = None,
    ) -> Any:
        """Call a documented operation from inside a tool. Returns parsed JSON with sensitive fields masked."""
        op, _, data = self.execute(operation_id, path=path, query=query, body=body, variables=variables)
        return mask(data, op.get("sensitive") or [])

    def execute(
        self,
        operation_id: str,
        *,
        path: Mapping[str, Any] | None = None,
        query: Mapping[str, Any] | None = None,
        body: Any = None,
        variables: Mapping[str, Any] | None = None,
        probe: bool = False,
    ) -> tuple[dict[str, Any], int, Any]:
        """Guard, build and send. Returns (operation, status, unmasked data). Tools use `call` instead."""
        op = self.spec.check(operation_id, tool=_current_tool.get(), probe=probe)
        method, url, params, payload = self._build(operation_id, op, path or {}, query or {}, body, variables)
        status, data = self._send(op, method, url, params, payload)
        return op, status, data

    def _check_host(self, request: httpx.Request) -> None:
        """Every request, redirects and login steps included, stays on the documented hosts."""
        host = request.url.host
        local = host in ("127.0.0.1", "localhost")
        if host not in self._hosts or (request.url.scheme != "https" and not local):
            raise GuardError(f"refused a request to {request.url.scheme}://{host}: not a documented host")

    # -- request construction -------------------------------------------------

    def _build(
        self,
        operation_id: str,
        op: dict[str, Any],
        path: Mapping[str, Any],
        query: Mapping[str, Any],
        body: Any,
        variables: Mapping[str, Any] | None,
    ) -> tuple[str, str, dict[str, Any], Any]:
        request = op["request"]
        wanted = set(_PLACEHOLDER.findall(request["path"]))
        if wanted != set(path):
            raise GuardError(f"'{operation_id}' needs path values {sorted(wanted)}, got {sorted(path)}")
        for name, value in path.items():
            # "." and ".." survive percent-encoding and would be resolved as path segments.
            if not str(value).strip(".") or any(ord(c) < 32 for c in str(value)):
                raise GuardError(f"'{operation_id}': path value for '{name}' is empty or not a valid identifier")
        # Percent-encode every value so an id can never change the path.
        resolved = _PLACEHOLDER.sub(lambda m: quote(str(path[m.group(1)]), safe=""), request["path"])

        documented = request.get("query") or {}
        unknown = set(query) - set(documented)
        if unknown:
            raise GuardError(f"'{operation_id}' has no documented query parameter(s) {sorted(unknown)}")
        missing = [n for n, spec in documented.items() if spec.get("required") and query.get(n) is None]
        if missing:
            raise GuardError(f"'{operation_id}' requires query parameter(s) {missing}")
        params = {name: value for name, value in query.items() if value is not None}

        graphql = request.get("graphql")
        if graphql:
            if body is not None:
                raise GuardError(f"'{operation_id}' is a GraphQL operation; pass variables, not a body")
            # The document comes from the documentation, never from the caller.
            payload: Any = {"query": graphql["document"], "variables": dict(variables or {})}
        else:
            if variables is not None:
                raise GuardError(f"'{operation_id}' is not a GraphQL operation")
            if body is not None and "body" not in request:
                raise GuardError(f"'{operation_id}' has no documented request body")
            payload = body
        if payload is not None and MASK in json.dumps(payload, default=str):
            raise GuardError(
                "the request contains a masked value. Masked fields must not be written back; "
                "leave them out or use the dedicated tool for sensitive fields."
            )
        return request["method"], self.spec.base_url + resolved, params, payload

    # -- the single network path ----------------------------------------------

    def _send(self, op: dict[str, Any], method: str, url: str, params: dict[str, Any], payload: Any) -> tuple[int, Any]:
        env = self._env if self._env is not None else config.load_env()
        if self._session is None:
            return self._request(op, method, url, params, payload, env)
        with self._lock:  # a login must not interleave with other requests
            if not self._session.active:
                self._session.login(self.spec.auth, env)
            try:
                return self._request(op, method, url, params, payload, env)
            except ApiError as error:
                if error.kind != "auth":
                    raise
                if self._session.just_logged_in():
                    raise ApiError(
                        f"the service refused the session right after a fresh login (HTTP {error.status}); "
                        "not trying again",
                        kind="auth",
                        status=error.status,
                    ) from error
                self._session.login(self.spec.auth, env)
                if op["kind"] != "read":
                    raise ApiError(
                        "the session had expired and was renewed. The call was not repeated automatically: "
                        "check the current state, then call again.",
                        kind="auth",
                        status=error.status,
                    ) from error
                return self._request(op, method, url, params, payload, env)

    def _request(
        self, op: dict[str, Any], method: str, url: str, params: dict[str, Any], payload: Any, env: Mapping[str, str]
    ) -> tuple[int, Any]:
        request = op["request"]
        auth_headers, auth_params = auth.credentials(self.spec.auth, env)
        headers = {"Accept": "application/json", "User-Agent": f"{config.SERVICE}-mcp (MCPMill)"}
        headers.update(request.get("headers") or {})
        headers.update(auth_headers)
        if self._session is not None:
            headers.update(self._session.headers(method))
        form = "x-www-form-urlencoded" in (request.get("body") or {}).get("content_type", "")
        content = {"data": payload} if form else {"json": payload}

        with self._lock:  # one request at a time
            now = time.monotonic()
            if now < self._cooldown_until:
                wait = int(self._cooldown_until - now) + 1
                raise ApiError(f"rate limited by the API; try again in about {wait} s", kind="rate_limit", status=429)
            if now < self._next_allowed:
                time.sleep(self._next_allowed - now)
            self._next_allowed = time.monotonic() + self._min_interval
            try:
                with self._http.stream(
                    method, url, params={**params, **auth_params}, headers=headers, **content
                ) as response:
                    status = response.status_code
                    content_type = response.headers.get("content-type", "")
                    retry_after = response.headers.get("retry-after", "")
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > self._max_bytes:
                            raise ApiError(
                                f"the response is larger than {self._max_bytes} bytes; "
                                "narrow the request with paging or filters",
                                kind="too_large",
                                status=status,
                            )
                        chunks.append(chunk)
            except httpx.HTTPError as error:
                raise ApiError(f"could not reach the API: {type(error).__name__}") from error
            raw = b"".join(chunks)

            if status == 429:
                seconds = int(retry_after) if retry_after.isdigit() else 60
                self._cooldown_until = time.monotonic() + min(seconds, 900)
                raise ApiError(f"rate limited by the API; pausing for {seconds} s", kind="rate_limit", status=status)

        if status in (401, 403):
            if "json" not in content_type and _CHALLENGE.search(raw[:4000].decode("utf-8", "replace")):
                raise ApiError(
                    "the API answered with a bot challenge; stop and tell the user", kind="challenge", status=status
                )
            raise ApiError(
                f"the API rejected the credentials or the session (HTTP {status}). "
                f"Check {config.service_dir() / '.env'}",
                kind="auth",
                status=status,
            )
        if 300 <= status < 400:
            raise ApiError(
                f"unexpected redirect (HTTP {status}); the session may have expired", kind="auth", status=status
            )
        if status >= 400:
            # The documented path, not the resolved URL: ids in it are the user's data.
            raise ApiError(f"the API returned HTTP {status} for {method} {request['path']}", status=status)
        if not raw:
            return status, None
        if op["response"].get("format") == "text":
            return status, raw.decode("utf-8", "replace")
        try:
            return status, json.loads(raw)
        except ValueError as error:
            got = content_type or "unknown content type"
            raise ApiError(f"expected JSON but got '{got}'", status=status) from error
