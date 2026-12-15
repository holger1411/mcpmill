"""Turn locally stored credentials into request headers or query parameters.

Credential values never appear in logs, errors or tool results.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from . import config


class AuthError(Exception):
    """Credentials are missing or were rejected."""


def _require(env: Mapping[str, str], name: str) -> str:
    value = env.get(name)
    if not value:
        raise AuthError(f"{name} is not set. Add it to {config.service_dir() / '.env'} (file mode 600).")
    return value


def credentials(auth: Mapping[str, Any], env: Mapping[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Return (headers, query parameters) to add to every request."""
    pattern = auth["pattern"]
    if pattern in ("none", "session"):  # a session's cookies and headers come from session.py
        return {}, {}
    if pattern == "api_key":
        key = auth["api_key"]
        value = _require(env, key["env"])
        return ({key["name"]: value}, {}) if key["in"] == "header" else ({}, {key["name"]: value})
    if pattern == "bearer_token":
        return {"Authorization": f"Bearer {_require(env, auth['bearer_token']['env'])}"}, {}
    return custom(auth, env)


def custom(auth: Mapping[str, Any], env: Mapping[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Service-specific flow (token exchange, refresh). Implement it here and describe it in docs/api.md.

    Token requests must go through the same documented-operations discipline: add the token
    endpoint to api/operations.yaml and keep the host fixed to the documented one.
    """
    raise NotImplementedError("auth.pattern is 'custom' but auth.custom() is not implemented")


def login(http: Any, base_url: str, auth: Mapping[str, Any], env: Mapping[str, str]) -> dict[str, dict[str, str]]:
    """Service-specific login for auth.pattern 'session'. Implement it here and describe it in docs/api.md.

    `http` is a session.LoginHttp: `get(url)` follows redirects, `post(url, data=...)` submits a
    form and does not. Both are limited to the API host and auth.session.login_hosts, and the
    cookies they collect become the session. Read the credentials with `_require(env, NAME)`.
    Raise AuthError with a specific message when the login is refused or asks for a further step
    (second factor, CAPTCHA): a human has to solve those. Never put a credential in a message.

    Return the headers the session needs, both optional:
        {"headers": {...every request...}, "unsafe_headers": {...non-GET requests, e.g. a CSRF token...}}
    """
    raise NotImplementedError("auth.pattern is 'session' but auth.login() is not implemented")
