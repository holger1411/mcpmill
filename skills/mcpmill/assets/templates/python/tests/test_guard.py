"""The guard must refuse forbidden calls before they reach the network.

These tests use an invented API description, so they hold no matter what the real
api/operations.yaml contains. Keep them; add project-specific tests next to them.
"""

from __future__ import annotations

import httpx
import pytest

from __PKG__.client import MASK, ApiClient, ApiError, tool_scope
from __PKG__.spec import GuardError, Spec


def evidence(level: str = "verified", source: str = "official_docs") -> dict:
    return {"level": level, "source": source, "date": "2026-01-01"}


def make_spec(enabled: set[str] | None = None) -> Spec:
    data = {
        "mcpmill": 1,
        "service": "demo",
        "base_url": "https://api.demo.invalid",
        "auth": {"pattern": "none"},
        "limits": {"min_interval_seconds": 0, "max_response_bytes": 2048},
        "operations": {
            "list_things": {
                "summary": "List things",
                "kind": "read",
                "request": {"method": "GET", "path": "/things", "query": {"limit": {"type": "integer"}}},
                "response": {"status": 200},
                "evidence": evidence(),
                "sensitive": ["iban"],
            },
            "get_thing": {
                "summary": "One thing",
                "kind": "read",
                "request": {"method": "GET", "path": "/things/{thing_id}"},
                "response": {"status": 200},
                "evidence": evidence(),
            },
            "rename_thing": {
                "summary": "Rename a thing",
                "kind": "write",
                "request": {"method": "PATCH", "path": "/things/{thing_id}", "body": {}},
                "response": {"status": 200},
                "evidence": evidence("documented"),
            },
            "guessed_write": {
                "summary": "A write nobody has seen",
                "kind": "write",
                "request": {"method": "POST", "path": "/guess", "body": {}},
                "response": {"status": 200},
                "evidence": evidence("inferred", "human"),
            },
            "delete_account": {
                "summary": "Delete the account",
                "kind": "destructive",
                "blocked": "account_deletion",
                "request": {"method": "DELETE", "path": "/account"},
                "response": {"status": 204},
                "evidence": evidence("documented"),
            },
            "hidden_admin": {
                "summary": "Seen only in shipped JavaScript",
                "kind": "read",
                "request": {"method": "GET", "path": "/admin"},
                "response": {"status": 200},
                "evidence": evidence("documented", "js_bundle"),
            },
            "search": {
                "summary": "GraphQL search",
                "kind": "read",
                "side_effect_reviewed": True,
                "request": {
                    "method": "POST",
                    "path": "/graphql",
                    "graphql": {"operation_type": "query", "document": "query Q($t: String) { search(t: $t) { id } }"},
                },
                "response": {"status": 200},
                "evidence": evidence(),
            },
        },
        "tools": {
            "things": {"operations": ["list_things", "get_thing"]},
            "rename": {"operations": ["get_thing", "rename_thing"]},
            "guess": {"operations": ["guessed_write"]},
            "danger": {"operations": ["delete_account"]},
            "admin": {"operations": ["hidden_admin"]},
            "find": {"operations": ["search"]},
        },
    }
    return Spec(data, enabled)


class Recorder:
    def __init__(self, payload: object = None, status: int = 200, raw: bytes | None = None) -> None:
        self.requests: list[httpx.Request] = []
        self.payload, self.status, self.raw = payload, status, raw

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.raw is not None:
            return httpx.Response(self.status, content=self.raw, headers={"content-type": "application/json"})
        return httpx.Response(self.status, json=self.payload)


def make_client(recorder: Recorder, enabled: set[str] | None = None) -> ApiClient:
    return ApiClient(make_spec(enabled), transport=httpx.MockTransport(recorder), env={})


@pytest.mark.parametrize(
    ("tool", "operation", "kwargs", "enabled"),
    [
        ("things", "not_documented", {}, set()),
        ("things", "rename_thing", {"path": {"thing_id": 1}, "body": {}}, {"rename_thing"}),  # not this tool's
        ("rename", "rename_thing", {"path": {"thing_id": 1}, "body": {}}, set()),  # write not enabled
        ("guess", "guessed_write", {"body": {}}, {"guessed_write"}),  # inferred write, even if enabled
        ("danger", "delete_account", {}, {"delete_account"}),  # blocked, even if enabled
        ("admin", "hidden_admin", {}, set()),  # only known from a JS bundle
        ("things", "list_things", {"query": {"offset": 5}}, set()),  # undocumented parameter
        ("things", "get_thing", {}, set()),  # missing path value
        ("things", "get_thing", {"path": {"thing_id": ".."}}, set()),  # dot segment would climb the path
        ("things", "get_thing", {"path": {"thing_id": "."}}, set()),
        ("things", "get_thing", {"path": {"thing_id": ""}}, set()),
        ("things", "list_things", {"body": {"x": 1}}, set()),  # body on an operation without one
        ("find", "search", {"body": {"query": "mutation { wipe }"}}, set()),  # caller-supplied GraphQL
    ],
)
def test_forbidden_calls_never_reach_the_network(tool, operation, kwargs, enabled):
    recorder = Recorder()
    client = make_client(recorder, enabled)
    with tool_scope(tool), pytest.raises(GuardError):
        client.call(operation, **kwargs)
    assert recorder.requests == []


def test_call_outside_a_tool_is_refused():
    recorder = Recorder()
    with pytest.raises(GuardError):
        make_client(recorder).call("list_things")
    assert recorder.requests == []


def test_probe_reads_but_never_writes():
    recorder = Recorder([])
    client = make_client(recorder, {"rename_thing"})
    client.execute("list_things", probe=True)
    with pytest.raises(GuardError):
        client.execute("rename_thing", path={"thing_id": 1}, body={}, probe=True)
    assert len(recorder.requests) == 1


def test_enabled_write_goes_through():
    recorder = Recorder({"ok": True})
    client = make_client(recorder, {"rename_thing"})
    with tool_scope("rename"):
        assert client.call("rename_thing", path={"thing_id": 7}, body={"name": "new"}) == {"ok": True}
    assert recorder.requests[0].method == "PATCH"
    assert recorder.requests[0].url.path == "/things/7"


def test_tool_is_offered_only_when_all_its_operations_are_callable():
    assert make_spec().tool_available("things")
    assert not make_spec().tool_available("rename")
    assert make_spec({"rename_thing"}).tool_available("rename")
    assert not make_spec({"delete_account"}).tool_available("danger")
    assert not make_spec({"guessed_write"}).tool_available("guess")


def test_path_values_cannot_change_the_path():
    recorder = Recorder({})
    client = make_client(recorder)
    with tool_scope("things"):
        client.call("get_thing", path={"thing_id": "../account?x=1"})
    assert recorder.requests[0].url.raw_path == b"/things/..%2Faccount%3Fx%3D1"


def test_graphql_document_comes_from_the_documentation():
    recorder = Recorder({"data": {}})
    client = make_client(recorder)
    with tool_scope("find"):
        client.call("search", variables={"t": "x"})
    sent = recorder.requests[0].content.decode()
    assert "query Q" in sent and "mutation" not in sent


@pytest.mark.parametrize(
    "document",
    [
        "mutation { wipe }",
        "# looks harmless\nmutation { wipe }",  # a comment before the keyword
        "fragment F on Thing { id } mutation { wipe }",  # a fragment before the operation
        "query A { things { id } } mutation B { wipe }",  # a second operation
        "subscription { things { id } }",
        "query { things { id }",  # not valid GraphQL
    ],
)
def test_graphql_read_that_is_not_a_single_query_never_reaches_the_network(document):
    spec = make_spec()
    spec.data["operations"]["search"]["request"]["graphql"]["document"] = document
    spec = Spec(spec.data)
    recorder = Recorder({"data": {}})
    client = ApiClient(spec, transport=httpx.MockTransport(recorder), env={})
    with tool_scope("find"), pytest.raises(GuardError):
        client.call("search", variables={"t": "x"})
    with pytest.raises(GuardError):
        client.execute("search", probe=True)
    assert recorder.requests == []
    assert not spec.tool_available("find")


def test_sensitive_fields_are_masked_and_not_written_back():
    recorder = Recorder([{"id": 1, "iban": "XX00 1234"}])
    client = make_client(recorder, {"rename_thing"})
    with tool_scope("things"):
        assert client.call("list_things") == [{"id": 1, "iban": MASK}]
    with tool_scope("rename"), pytest.raises(GuardError):
        client.call("rename_thing", path={"thing_id": 1}, body={"iban": MASK})
    assert len(recorder.requests) == 1


def test_oversized_response_is_cut_off():
    client = make_client(Recorder(raw=b"[" + b"1," * 5000 + b"1]"))
    with tool_scope("things"), pytest.raises(ApiError) as caught:
        client.call("list_things")
    assert caught.value.kind == "too_large"


def test_rate_limit_stops_further_requests():
    recorder = Recorder({}, status=429)
    client = make_client(recorder)
    with tool_scope("things"):
        for _ in range(2):
            with pytest.raises(ApiError) as caught:
                client.call("list_things")
            assert caught.value.kind == "rate_limit"
    assert len(recorder.requests) == 1  # the second call was stopped locally
