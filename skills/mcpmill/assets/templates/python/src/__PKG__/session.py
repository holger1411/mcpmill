"""Login sessions, for services that have no API key (auth.pattern: session).

The service-specific steps live in `auth.login()`. This module gives that function a
narrow HTTP interface, keeps the resulting cookies and per-session headers, and stores
them outside the repository so the next process does not have to log in again.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from typing import Any

import httpx

from . import auth, config

MAX_LOGIN_REQUESTS = 12
RELOGIN_PAUSE = 60.0  # seconds; a session refused right after a fresh login is a real refusal


class LoginHttp:
    """What `auth.login()` may do: fetch pages and submit a form, on the documented hosts only.

    The host limit is enforced by the client's request hook, so it also covers redirects.
    """

    def __init__(self, http: httpx.Client) -> None:
        self._http = http
        self._left = MAX_LOGIN_REQUESTS

    def _spend(self) -> None:
        if self._left <= 0:
            raise auth.AuthError("the login needed more requests than allowed; stopping")
        self._left -= 1

    def get(self, url: str, *, headers: Mapping[str, str] | None = None) -> httpx.Response:
        self._spend()
        return self._http.get(url, headers=dict(headers or {}), follow_redirects=True)

    def post(self, url: str, *, data: Mapping[str, str], headers: Mapping[str, str] | None = None) -> httpx.Response:
        """Submit a form. Redirects are not followed; a 307/308 would resend the credentials elsewhere."""
        self._spend()
        response = self._http.post(url, data=dict(data), headers=dict(headers or {}), follow_redirects=False)
        if response.status_code in (307, 308):
            raise auth.AuthError("the login service tried to forward the credentials to another address; stopped")
        return response


class SessionStore:
    def __init__(self, http: httpx.Client, base_url: str, hosts: set[str]) -> None:
        self._http = http
        self._base_url = base_url
        self._hosts = hosts
        self._extras: dict[str, dict[str, str]] = {}
        self._last_login: float | None = None
        self.active = False
        self._load()

    @property
    def path(self) -> Any:
        return config.service_dir() / "session.json"

    def _load(self) -> None:
        """A missing or damaged file only means: log in again."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            cookies = [c for c in data["cookies"] if c["domain"] in self._hosts]
            extras = {k: dict(v) for k, v in data.get("extras", {}).items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return
        for cookie in cookies:
            self._http.cookies.set(cookie["name"], cookie["value"], domain=cookie["domain"], path=cookie["path"])
        self._extras = extras
        self.active = bool(cookies)

    def save(self) -> None:
        cookies = [
            {"name": c.name, "value": c.value, "domain": c.domain.lstrip("."), "path": c.path or "/"}
            for c in self._http.cookies.jar
            if c.domain and c.domain.lstrip(".") in self._hosts
        ]
        folder = config.service_dir()
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)
        payload = json.dumps({"saved_at": int(time.time()), "cookies": cookies, "extras": self._extras})
        handle = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            file.write(payload)
        os.chmod(self.path, 0o600)

    def headers(self, method: str) -> dict[str, str]:
        """Headers for every request, plus those only state-changing methods need (CSRF tokens)."""
        result = dict(self._extras.get("headers") or {})
        if method not in ("GET", "HEAD", "OPTIONS"):
            result.update(self._extras.get("unsafe_headers") or {})
        return result

    def just_logged_in(self) -> bool:
        return self._last_login is not None and time.monotonic() - self._last_login < RELOGIN_PAUSE

    def login(self, auth_config: Mapping[str, Any], env: Mapping[str, str]) -> None:
        self._http.cookies.clear()
        self._extras = {}
        self.active = False
        self._last_login = time.monotonic()
        extras = auth.login(LoginHttp(self._http), self._base_url, auth_config, env) or {}
        self._extras = {k: dict(v) for k, v in extras.items() if k in ("headers", "unsafe_headers")}
        self.active = True
        self.save()
