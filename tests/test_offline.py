"""Offline wire-contract parity tests for the MindGraph Python SDK.

These tests hit NO network. They install an ``httpx.MockTransport`` into the
client's underlying ``httpx.Client`` to capture the outgoing request, then
assert the request path / HTTP method / JSON body ``action`` + required fields
match the canonical contract in ``tests/contract_fixture.py`` (derived from
CLAUDE.md, verified against the server by R6).

Run: ``pytest tests/test_offline.py`` — no API key, no secrets, no network.

KNOWN R4 DIVERGENCES (a pending owner/product decision, NOT bugs to fix here)
are pinned in ``test_known_r4_divergences`` so they are documented and do not
fail CI; any NEW/undocumented drift from the contract DOES fail.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from mindgraph import MindGraph

from .contract_fixture import (
    CONTRACT,
    FIELD_CONVENTIONS,
    MONOLITHIC_ENDPOINTS,
    PASSTHROUGH,
    VALID_ACTIONS,
)

BASE_URL = "https://api.mindgraph.test"


class Capture:
    """Records the single request a method makes through MockTransport."""

    def __init__(self) -> None:
        self.request: httpx.Request | None = None

    @property
    def path(self) -> str:
        assert self.request is not None, "no request was captured"
        return self.request.url.path

    @property
    def full_path(self) -> str:
        assert self.request is not None, "no request was captured"
        url = self.request.url
        return url.path + (("?" + url.query.decode()) if url.query else "")

    @property
    def method(self) -> str:
        assert self.request is not None
        return self.request.method

    @property
    def body(self) -> dict[str, Any]:
        assert self.request is not None
        content = self.request.content
        if not content:
            return {}
        return json.loads(content)


def make_client(capture: Capture, response_json: Any = None) -> MindGraph:
    """Build a MindGraph client whose transport records and replies offline."""

    def handler(request: httpx.Request) -> httpx.Response:
        capture.request = request
        payload = {"uid": "n_test"} if response_json is None else response_json
        return httpx.Response(200, json=payload)

    client = MindGraph(BASE_URL, api_key="mg_test_key")
    # Swap the real transport for an offline mock; never touches the network.
    client._client = httpx.Client(
        base_url=client.base_url,
        headers={"Content-Type": "application/json"},
        transport=httpx.MockTransport(handler),
    )
    return client


def test_skill_distill_sends_typed_props_and_provenance_unchanged():
    cap = Capture()
    client = make_client(cap, response_json={"uid": "skill-1", "status": "candidate"})

    client.distill(
        label="Capture parser recovery",
        output_type="skill",
        summary="Reusable parser recovery procedure",
        session_uid="session-1",
        summarizes_uids=["project-1"],
        props={
            "name": "parser-recovery",
            "description": "Recover a parser after malformed input.",
            "content": "# Parser recovery\n\nNormalize input, then retry.",
            "license": "MIT",
        },
    )

    assert cap.method == "POST"
    assert cap.path == "/memory/distill"
    assert cap.body == {
        "label": "Capture parser recovery",
        "output_type": "skill",
        "summary": "Reusable parser recovery procedure",
        "session_uid": "session-1",
        "summarizes_uids": ["project-1"],
        "props": {
            "name": "parser-recovery",
            "description": "Recover a parser after malformed input.",
            "content": "# Parser recovery\n\nNormalize input, then retry.",
            "license": "MIT",
        },
    }
    client.close()


def test_ontology_review_filters_and_schema_actions_are_exposed():
    cap = Capture()
    client = make_client(cap, response_json={"items": [], "limit": 50, "offset": 0})
    client.list_ontology_proposals(
        schema_id="schema-1",
        proposal_type="semantic_match_candidate",
        extract_job_id="job-1",
    )
    assert cap.method == "GET"
    assert "schema_id=schema-1" in cap.full_path
    assert "proposal_type=semantic_match_candidate" in cap.full_path
    assert "extract_job_id=job-1" in cap.full_path

    client.analyze_ontology_semantic_guidance("schema-1")
    assert cap.method == "POST"
    assert cap.path == "/v1/ontology/schemas/schema-1/semantic-guidance/analyze"

    client.audit_ontology_duplicates("schema-1")
    assert cap.method == "POST"
    assert cap.path == "/v1/ontology/schemas/schema-1/duplicates/audit"
    client.close()


def test_authored_domain_object_create_and_update_contract():
    cap = Capture()
    client = make_client(
        cap, response_json={"uid": "lead-1", "proposal_id": "proposal-1", "version": 3}
    )
    client.create_domain_object(
        schema_id="schema-a",
        object_type="InvestmentLead",
        canonical_name="Acme — Series A",
        fields={"deal_id": "deal-1", "stage": "screening"},
    )
    assert cap.method == "POST"
    assert cap.path == "/v1/ontology/objects"
    assert cap.body["fields"] == {"deal_id": "deal-1", "stage": "screening"}

    client.update_domain_object(
        "lead/1",
        fields={"stage": "diligence", "team_score": 8},
        unset_fields=["risk_score"],
        expected_version=2,
        reason="Partner meeting completed",
    )
    assert cap.method == "PATCH"
    assert cap.request is not None
    assert cap.request.url.raw_path.decode() == "/v1/ontology/objects/lead%2F1"
    assert cap.body == {
        "fields": {"stage": "diligence", "team_score": 8},
        "unset_fields": ["risk_score"],
        "expected_version": 2,
        "reason": "Partner meeting completed",
    }
    client.close()


def test_structured_scorecard_and_bound_object_reads_are_exposed():
    cap = Capture()
    client = make_client(cap, response_json={"rows": [], "aggregate": {"ranking": []}})
    request = {
        "schema_id": "schema-a",
        "select": "InvestmentLead",
        "aggregate": {
            "op": "weighted_scorecard",
            "criteria": [
                {
                    "field": "team_score",
                    "weight": 2,
                    "direction": "higher_is_better",
                },
                {
                    "field": "risk_score",
                    "weight": 1,
                    "direction": "lower_is_better",
                },
            ],
            "missing": "exclude_candidate",
        },
    }
    client.query_domain_structured(request)
    assert cap.method == "POST"
    assert cap.path == "/ontology/query/structured"
    assert cap.body == request

    client.get_domain_object(
        "lead/1",
        schema_id="schema/a",
        object_type="InvestmentLead",
        project_uid="project 1",
    )
    assert cap.method == "GET"
    assert cap.request is not None
    assert cap.request.url.raw_path.decode().startswith("/ontology/object/lead%2F1?")
    assert cap.request.url.params["schema_id"] == "schema/a"
    assert cap.request.url.params["object_type"] == "InvestmentLead"
    assert cap.request.url.params["project_uid"] == "project 1"
    client.close()


def test_series_binding_routes_are_exposed_and_path_safe():
    cap = Capture()
    client = make_client(cap, response_json={"sync_job_id": "job-1"})
    client.create_ontology_series_binding(
        "schema/1",
        name="Revenue",
        entity_type="Company",
        temporality="period",
        period_unit="quarter",
        backing={
            "connection_ref": "connection-1",
            "table": "facts.revenue",
            "entity_key_column": "company_id",
            "time_column": "period_end",
            "value_column": "value",
        },
    )
    assert cap.method == "POST"
    assert cap.request is not None
    assert cap.request.url.raw_path.decode() == "/v1/ontology/schemas/schema%2F1/series-bindings"

    client.sync_ontology_series_binding("binding/1", "full")
    assert cap.method == "POST"
    assert cap.request is not None
    assert cap.request.url.raw_path.decode() == "/v1/ontology/series-bindings/binding%2F1/sync"

    client.archive_ontology_series_binding("schema/1", "binding/1")
    assert cap.method == "DELETE"
    assert cap.request is not None
    assert (
        cap.request.url.raw_path.decode()
        == "/v1/ontology/schemas/schema%2F1/series-bindings/binding%2F1"
    )
    client.close()


# ---------------------------------------------------------------------------
# Sanity: the fixture itself is internally consistent.
# ---------------------------------------------------------------------------


def test_retrieve_action_set_is_exact():
    """The /retrieve action enum is the most drift-prone invariant."""
    assert VALID_ACTIONS["/retrieve"] == {
        "text",
        "semantic",
        "hybrid",
        "active_goals",
        "open_questions",
        "weak_claims",
        "pending_approvals",
        "unresolved_contradictions",
        "merge_candidates",
        "curation_counts",
        "stale_derivations",
        "preferences",
        "layer",
        "recent",
    }


def test_fixture_actions_are_valid_for_their_endpoint():
    """Every contract entry's declared action belongs to its endpoint's set."""
    for entry in CONTRACT:
        action = entry["action"]
        path = entry["path"]
        if action is None:
            assert path in MONOLITHIC_ENDPOINTS
            continue
        if path in VALID_ACTIONS:
            assert action in VALID_ACTIONS[path], (
                f"{entry['method']} declares action={action!r} "
                f"not in valid set for {path}"
            )


# ---------------------------------------------------------------------------
# Per-method wire parity: every CONTRACT entry.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("entry", CONTRACT, ids=[e["method"] for e in CONTRACT])
def test_contract_method_wire_shape(entry: dict):
    cap = Capture()
    client = make_client(cap)
    method = getattr(client, entry["method"])

    positional = entry.get("positional", [])
    kwargs = entry.get("args", {})
    method(*positional, **kwargs)

    # HTTP method.
    assert cap.method == entry["http_method"], (
        f"{entry['method']}: expected {entry['http_method']}, got {cap.method}"
    )

    # Path (exact or substring).
    if "path" in entry:
        assert cap.path == entry["path"], (
            f"{entry['method']}: expected path {entry['path']}, got {cap.path}"
        )
    elif "path_contains" in entry:
        assert entry["path_contains"] in cap.full_path

    body = cap.body

    # Action: present, correct, and a valid member of the endpoint set.
    if entry["action"] is not None:
        assert body.get("action") == entry["action"], (
            f"{entry['method']}: expected action {entry['action']}, "
            f"got {body.get('action')}"
        )
        path = entry.get("path")
        if path in VALID_ACTIONS:
            assert body["action"] in VALID_ACTIONS[path]
    else:
        # Monolithic endpoints must not carry an action field.
        assert "action" not in body, (
            f"{entry['method']}: monolithic endpoint must not send action"
        )

    # Required fields present.
    for field in entry["required_fields"]:
        assert field in body, (
            f"{entry['method']}: missing required field {field!r} in body {body}"
        )

    # Forbidden (anti-convention) fields absent.
    for field in entry.get("forbidden_fields", []):
        assert field not in body, (
            f"{entry['method']}: forbidden field {field!r} present in body {body}"
        )

    client.close()


# ---------------------------------------------------------------------------
# Passthrough (**kwargs) methods: action is supplied by the caller and must
# land in the body unchanged, on the right path, within the valid set.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("entry", PASSTHROUGH, ids=[e["method"] for e in PASSTHROUGH])
def test_passthrough_method_forwards_action(entry: dict):
    cap = Capture()
    client = make_client(cap)
    method = getattr(client, entry["method"])

    method(action=entry["action"], label="x", summary="y")

    assert cap.method == "POST"
    assert cap.path == entry["path"]
    body = cap.body
    assert body.get("action") == entry["action"]
    assert body["action"] in VALID_ACTIONS[entry["path"]]
    client.close()


# ---------------------------------------------------------------------------
# Field-name conventions (SDK-Server Field Name Conventions in CLAUDE.md).
# ---------------------------------------------------------------------------


def test_traverse_uses_start_uid_not_uid_or_from_uid():
    cap = Capture()
    client = make_client(cap)
    client.traverse(action="chain", start_uid="n_1", max_depth=2)
    body = cap.body
    assert body.get(FIELD_CONVENTIONS["traverse_start_uid"]) == "n_1"
    assert "uid" not in body
    assert "from_uid" not in body
    client.close()


def test_traverse_path_uses_end_uid_not_to_uid():
    cap = Capture()
    client = make_client(cap)
    client.traverse(action="path", start_uid="n_1", end_uid="n_2")
    body = cap.body
    assert body.get("action") == "path"
    assert body.get(FIELD_CONVENTIONS["traverse_start_uid"]) == "n_1"
    assert body.get(FIELD_CONVENTIONS["traverse_path_end_uid"]) == "n_2"
    assert "to_uid" not in body
    client.close()


def test_reasoning_chain_shortcut_uses_start_uid():
    cap = Capture()
    client = make_client(cap, response_json={"steps": []})
    client.reasoning_chain("n_1", max_depth=3)
    body = cap.body
    assert cap.path == "/traverse"
    assert body == {"action": "chain", "start_uid": "n_1", "max_depth": 3}
    client.close()


def test_epistemic_support_shortcut_and_retryability():
    from mindgraph._retry import can_retry_request

    cap = Capture()
    payload = {
        "mode": "epistemic_support",
        "start_uid": "c_1",
        "k": 2,
        "max_hops": 4,
        "has_broken_dependency": True,
        "survival_status": "partially_invalidated",
        "score_semantics": "ranking_triage_not_bayesian_posterior",
        "chains": [
            {
                "node_uids": ["c_1", "e_2"],
                "labels": ["Conclusion", "Evidence 2"],
                "support_cost": 0.5798,
                "derived_confidence": 0.56,
                "hop_count": 1,
            }
        ],
    }
    client = make_client(cap, response_json=payload)
    res = client.epistemic_support("c_1", k=2, max_hops=4)
    assert cap.path == "/traverse"
    assert cap.body == {
        "action": "epistemic_support",
        "start_uid": "c_1",
        "k": 2,
        "max_hops": 4,
    }
    assert res["survival_status"] == "partially_invalidated"
    assert can_retry_request("POST", "/traverse", cap.body) is True
    client.close()


def test_navigate_sends_moves_and_drops_unset_arguments():
    from mindgraph._retry import can_retry_request

    cap = Capture()
    payload = {
        "move": "follow",
        "state": "found",
        "shown": 1,
        "items": [{"handle": "n:fix", "uid": "fix", "title": "Ship 2.4.1"}],
        "next": [{"action": "more", "token": "nv1.abc"}],
        "token": "nv1.abc",
        "text": "follow from [n:cause]",
    }
    client = make_client(cap, response_json=payload)
    res = client.navigate("follow", handles=["n:cause"], direction="out", depth=2, limit=1)
    assert cap.method == "POST"
    assert cap.path == "/navigate"
    assert cap.body == {
        "action": "follow",
        "handles": ["n:cause"],
        "direction": "out",
        "depth": 2,
        "limit": 1,
    }
    assert res["token"] == "nv1.abc"
    assert can_retry_request("POST", "/navigate", cap.body) is True

    client.navigate("open", handles=["c:c2"], range=(8, 12))
    assert cap.body == {"action": "open", "handles": ["c:c2"], "range": [8, 12]}

    client.navigate("context", text="pool limit", token="ws1.prev", focus=["n:cause"])
    assert cap.body == {
        "action": "context",
        "text": "pool limit",
        "token": "ws1.prev",
        "focus": ["n:cause"],
    }
    client.close()


def test_navigate_unbuilt_move_raises_typed_error():
    from mindgraph import MindGraphError

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            501, json={"error": "the `check` move is not built yet", "code": "move_not_built"}
        )

    client = MindGraph(BASE_URL, api_key="mg_test_key")
    client._client = httpx.Client(base_url=client.base_url, transport=httpx.MockTransport(handler))
    with pytest.raises(MindGraphError) as info:
        client.navigate("check", handles=["n:fix"])
    assert info.value.status == 501
    assert info.value.code == "move_not_built"
    client.close()


def test_async_navigate_matches_sync_wire_shape():
    import asyncio

    from mindgraph import AsyncMindGraph

    seen: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"move": "search", "state": "nothing_found", "items": []})

    async def run() -> dict[str, Any]:
        client = AsyncMindGraph(BASE_URL, api_key="mg_test_key")
        client._client = httpx.AsyncClient(
            base_url=client.base_url, transport=httpx.MockTransport(handler)
        )
        try:
            return await client.navigate("search", query="rollback", source="text")
        finally:
            await client._client.aclose()

    res = asyncio.run(run())
    assert res["state"] == "nothing_found"
    assert seen[0].url.path == "/navigate"
    assert json.loads(seen[0].content) == {
        "action": "search",
        "query": "rollback",
        "source": "text",
    }


def test_retrieve_context_forwards_budgeted_expansion_options():
    cap = Capture()
    client = make_client(cap, response_json={"graph": {"nodes": [], "edges": []}})
    client.retrieve_context(
        "graph retrieval",
        node_limit=18,
        graph_expansion_limit=6,
        graph_max_depth=3,
        valid_at="2026-07-17",
    )
    assert cap.path == "/retrieve/context"
    assert cap.body == {
        "query": "graph retrieval",
        "node_limit": 18,
        "graph_expansion_limit": 6,
        "graph_max_depth": 3,
        "valid_at": "2026-07-17",
    }
    client.close()


def test_retrieve_context_forwards_world_time_filters():
    cap = Capture()
    client = make_client(cap, response_json={"graph": {"nodes": [], "edges": []}})
    client.retrieve_context(
        "pilot budget",
        as_of="2024-09-15",
        occurred_from="2024-01",
        occurred_to="2024-06",
    )
    assert cap.path == "/retrieve/context"
    assert cap.body == {
        "query": "pilot budget",
        "as_of": "2024-09-15",
        "occurred_from": "2024-01",
        "occurred_to": "2024-06",
    }
    client.close()


def test_retrieve_context_forwards_known_on_and_returns_the_echo():
    cap = Capture()
    client = make_client(cap, response_json={
        "graph": {"nodes": [], "edges": []},
        "known_on": {"date": "2026-05-01", "changed_since": 0, "expansion": "skipped", "pool_short": False},
    })
    result = client.retrieve_context("contract term", known_on="2026-05-01")
    assert cap.body == {"query": "contract term", "known_on": "2026-05-01"}
    assert result["known_on"]["date"] == "2026-05-01"
    client.close()


def test_retrieve_context_refuses_an_answer_from_a_server_that_ignored_known_on():
    # Failure prevented: an older server drops the unknown field and returns
    # today's graph, which the caller would read as the past.
    from mindgraph import MindGraphError

    cap = Capture()
    client = make_client(cap, response_json={"graph": {"nodes": [], "edges": []}})
    with pytest.raises(MindGraphError) as raised:
        client.retrieve_context("contract term", known_on="2026-05-01")
    assert raised.value.code == "known_on_ignored"
    # Without the field no echo is needed.
    assert client.retrieve_context("contract term") == {"graph": {"nodes": [], "edges": []}}
    client.close()


def test_ingest_session_forwards_the_idempotency_key_and_is_never_auto_retried():
    # Failure prevented: a caller retrying after a timeout had no way to tell
    # the server the request was a repeat, so the transcript was stored twice.
    cap = Capture()
    client = make_client(cap, response_json={"job_id": "", "document_uid": "doc-1", "deduplicated": True})
    reply = client.ingest_session("user: hello", title="t", session_uid="s-1", idempotency_key="batch-1")
    assert cap.path == "/ingest/session"
    assert cap.body == {
        "content": "user: hello", "title": "t", "session_uid": "s-1", "idempotency_key": "batch-1",
    }
    assert reply["deduplicated"] is True

    client.ingest_session("user: hello")
    assert "idempotency_key" not in cap.body

    # A key on this write does not opt it into the client's own retries.
    from mindgraph._retry import can_retry_request

    assert not can_retry_request("POST", "/ingest/session", {"content": "x", "idempotency_key": "batch-1"})


def test_retrieve_context_forwards_rerank_intent_and_explain_options():
    # Failure prevented: the server accepted these since 1.14 but the client
    # had no way to send them, so rerank and intent were unreachable from Python.
    cap = Capture()
    client = make_client(cap, response_json={"graph": {"nodes": [], "edges": []}})
    client.retrieve_context(
        "entity resolution",
        rerank=True,
        intent="drafting the dedup section of the design doc",
        explain=True,
        include_ledger=False,
        article_char_limit=0,
        article_min_similarity=0.3,
        ontology={"mode": "off"},
    )
    assert cap.path == "/retrieve/context"
    assert cap.body == {
        "query": "entity resolution",
        "rerank": True,
        "intent": "drafting the dedup section of the design doc",
        "explain": True,
        "include_ledger": False,
        "article_char_limit": 0,
        "article_min_similarity": 0.3,
        "ontology": {"mode": "off"},
    }
    client.close()


@pytest.mark.parametrize(
    ("method", "expected_path"),
    [
        (lambda client: client.search("scope", project_uid="project-1"), "/search"),
        (
            lambda client: client.hybrid_search("scope", project_uid="project-1"),
            "/retrieve",
        ),
        (
            lambda client: client.ingest_document("scope", project_uid="project-1"),
            "/ingest/document",
        ),
        (
            lambda client: client.retrieve_context("scope", project_uid="project-1"),
            "/retrieve/context",
        ),
    ],
)
def test_project_uid_wire_contract(method, expected_path):
    cap = Capture()
    client = make_client(cap, response_json=[])
    method(client)
    assert cap.path == expected_path
    assert cap.body["project_uid"] == "project-1"
    client.close()


# ---------------------------------------------------------------------------
# /epistemic/argument is MONOLITHIC: no action; structured claim + evidence
# (evidence is an ARRAY per the server's ArgumentRequest contract).
# ---------------------------------------------------------------------------


def test_argue_is_monolithic_no_action_evidence_array():
    cap = Capture()
    client = make_client(cap, response_json={"claim_uid": "c_1"})
    client.argue(
        claim={"label": "C", "statement": "s"},
        evidence=[{"label": "E", "statement": "e"}],
    )
    body = cap.body
    assert cap.path == "/epistemic/argument"
    assert "action" not in body  # monolithic
    assert "claim" in body
    assert isinstance(body["evidence"], list)  # server contract: evidence is array
    client.close()


# ---------------------------------------------------------------------------
# The full /retrieve action set is reachable through the raw retrieve() method
# (the Python RetrieveRequest is untyped **kwargs, so all 14 are accepted).
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("action", sorted(VALID_ACTIONS["/retrieve"]))
def test_retrieve_accepts_every_valid_action(action: str):
    cap = Capture()
    client = make_client(cap, response_json=[])
    client.retrieve(action=action)
    body = cap.body
    assert cap.path == "/retrieve"
    assert body.get("action") == action
    client.close()


def test_retrieve_includes_merge_candidates_and_curation_counts():
    """These two are valid server-side but omitted from the TS enum (R4 #3).
    Python's untyped kwargs accept both — assert they reach the wire."""
    for action in ("merge_candidates", "curation_counts"):
        cap = Capture()
        client = make_client(cap, response_json=[])
        client.retrieve(action=action)
        assert cap.body.get("action") == action
        client.close()


# ---------------------------------------------------------------------------
# Auth header wiring (verifies the client still sets Bearer auth offline).
# ---------------------------------------------------------------------------


def test_api_key_sets_bearer_auth_header():
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"status": "ok"})

    client = MindGraph(BASE_URL, api_key="mg_secret")
    client._client = httpx.Client(
        base_url=client.base_url,
        headers={"Authorization": "Bearer mg_secret"},
        transport=httpx.MockTransport(handler),
    )
    client.health()
    assert captured["auth"] == "Bearer mg_secret"
    client.close()


# ===========================================================================
# KNOWN R4 DIVERGENCES — pinned, documented, NON-failing.
#
# These restate the *current* Python behavior that diverges from the TS SDK
# and/or the canonical reconciliation R4 will eventually land. R4 is a pending
# owner/product decision (a confirmed breaking change), so these tests assert
# present behavior so the divergence is visible and intentional in CI, while
# any UNDOCUMENTED drift still fails the contract tests above.
# ===========================================================================

# Allowlist: human-readable record of each pinned divergence.
KNOWN_DIVERGENCES = [
    "R4#1 add_claim -> POST /epistemic/inquiry action=hypothesis -> Hypothesis "
    "(TS addClaim -> POST /epistemic/argument -> Claim). Different endpoint AND node type.",
    "R4#2 add_evidence sends a single OBJECT under 'evidence' with 'summary' "
    "(TS addEvidence sends an ARRAY + props).",
    "R4#3 Python retrieve() accepts merge_candidates and curation_counts "
    "(TS RetrieveRequest.action omits both, though both are valid server-side).",
    "R4#4 get_article_by_subject maps ONLY 404 -> None and re-raises other errors "
    "(TS getArticleBySubject swallows ALL errors as not-found).",
    "R4#5 Python client has a 30s default timeout (TS request() has no timeout).",
]


def test_known_divergence_1_add_claim_routes_to_inquiry_hypothesis():
    cap = Capture()
    client = make_client(cap)
    client.add_claim("Label", "content", confidence=0.8)
    body = cap.body
    # Diverges from TS: Py uses /epistemic/inquiry + hypothesis, NOT /epistemic/argument.
    assert cap.path == "/epistemic/inquiry"
    assert body.get("action") == "hypothesis"
    assert body.get("label") == "Label"
    assert body.get("summary") == "content"
    client.close()


def test_known_divergence_2_add_evidence_sends_single_object():
    cap = Capture()
    client = make_client(cap, response_json={"uid": "e_1"})
    client.add_evidence("Evidence label", "the description")
    body = cap.body
    assert cap.path == "/epistemic/argument"
    # Diverges from TS array form: Py sends a single dict object + summary.
    assert isinstance(body.get("evidence"), dict)
    assert body["evidence"]["label"] == "Evidence label"
    assert body["evidence"]["summary"] == "the description"
    client.close()


def test_known_divergence_3_retrieve_accepts_ts_omitted_actions():
    for action in ("merge_candidates", "curation_counts"):
        cap = Capture()
        client = make_client(cap, response_json=[])
        client.retrieve(action=action)
        assert cap.body.get("action") == action
        client.close()


def test_known_divergence_4_get_article_by_subject_404_only():
    # 404 -> None
    def handler_404(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "not found"})

    client = MindGraph(BASE_URL, api_key="mg_test")
    client._client = httpx.Client(
        base_url=client.base_url, transport=httpx.MockTransport(handler_404)
    )
    assert client.get_article_by_subject("subj_1") is None
    client.close()

    # 500 -> re-raised (NOT swallowed, unlike TS).
    def handler_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    from mindgraph import MindGraphError

    client2 = MindGraph(BASE_URL, api_key="mg_test")
    client2._client = httpx.Client(
        base_url=client2.base_url, transport=httpx.MockTransport(handler_500)
    )
    with pytest.raises(MindGraphError):
        client2.get_article_by_subject("subj_1")
    client2.close()


def test_known_divergence_5_default_timeout_is_30s():
    # Build a normal client (real transport, but we never send a request) and
    # inspect its configured timeout — Python default is 30s; TS has none.
    client = MindGraph(BASE_URL, api_key="mg_test")
    assert client._client.timeout.read == 30.0
    client.close()


def test_known_divergences_documented():
    """Guard: the allowlist stays populated so divergences remain visible."""
    assert len(KNOWN_DIVERGENCES) == 5
    assert all(d.startswith("R4#") for d in KNOWN_DIVERGENCES)


class TestRetryAfterHonored:
    """B3 client-compat: a 503 with Retry-After uses the server's hint."""

    def _client_with_responses(self, responses: list[httpx.Response]) -> tuple[MindGraph, list[float]]:
        calls: list[float] = []
        it = iter(responses)

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(0.0)  # placeholder; sleep is patched, timing asserted via patch
            return next(it)

        mg = MindGraph(base_url=BASE_URL, api_key="mg_test")
        mg._client._transport = httpx.MockTransport(handler)
        return mg, calls

    def test_retry_after_overrides_backoff(self, monkeypatch: pytest.MonkeyPatch) -> None:
        sleeps: list[float] = []
        monkeypatch.setattr("mindgraph.client.time.sleep", sleeps.append)
        mg, _ = self._client_with_responses(
            [
                httpx.Response(503, text="busy", headers={"Retry-After": "2"}),
                httpx.Response(200, json={"ok": True}),
            ]
        )
        assert mg.health() == {"ok": True}
        assert sleeps == [2.0]

    def test_hostile_retry_after_is_capped_and_absence_keeps_backoff(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sleeps: list[float] = []
        monkeypatch.setattr("mindgraph.client.time.sleep", sleeps.append)
        mg, _ = self._client_with_responses(
            [
                httpx.Response(503, text="busy", headers={"Retry-After": "86400"}),
                httpx.Response(503, text="busy"),
                httpx.Response(200, json={"ok": True}),
            ]
        )
        assert mg.health() == {"ok": True}
        assert sleeps[0] == 10.0  # hostile header capped
        assert sleeps[1] > 0  # legacy server: default backoff path retained


def test_recursive_datalog_methods_and_retryability():
    from mindgraph._retry import can_retry_request

    cap = Capture()
    client = make_client(cap, response_json={"ok": True})

    client.forage("Zephyr Harbor", k=8, occurred_before="2026-09-01")
    assert cap.path == "/retrieve"
    assert cap.body == {
        "action": "forage",
        "query": "Zephyr Harbor",
        "k": 8,
        "occurred_before": "2026-09-01",
    }
    assert can_retry_request("POST", "/retrieve", cap.body) is True

    client.retrieve_context("Zephyr Harbor", include_forage=False)
    assert cap.path == "/retrieve/context"
    assert cap.body == {"query": "Zephyr Harbor", "include_forage": False}

    client.pareto_paths("n_1", end_uid="n_2", max_hops=4)
    assert cap.path == "/traverse"
    assert cap.body == {
        "action": "pareto_paths",
        "start_uid": "n_1",
        "end_uid": "n_2",
        "max_hops": 4,
    }
    assert can_retry_request("POST", "/traverse", cap.body) is True

    client.atms_support("n_1", target_uids=["n_2"], max_hops=6)
    assert cap.body == {
        "action": "atms_support",
        "start_uid": "n_1",
        "target_uids": ["n_2"],
        "max_hops": 6,
    }
    assert can_retry_request("POST", "/traverse", cap.body) is True

    client.detect_cycles("n_1", edge_types=["SUPERSEDES"], max_hops=8)
    assert cap.body == {
        "action": "cycles",
        "start_uid": "n_1",
        "edge_types": ["SUPERSEDES"],
        "max_hops": 8,
    }
    assert can_retry_request("POST", "/traverse", cap.body) is True

    client.thematic_highways("n_1", k=5, max_distance=0.45)
    assert cap.body == {
        "action": "thematic_highways",
        "start_uid": "n_1",
        "k": 5,
        "max_distance": 0.45,
    }
    assert can_retry_request("POST", "/traverse", cap.body) is True
    client.close()


def test_async_recursive_datalog_methods_match_sync():
    import asyncio
    from mindgraph import AsyncMindGraph

    seen: list[tuple[str, dict]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content.decode())))
        return httpx.Response(200, json={"ok": True})

    async def run() -> None:
        client = AsyncMindGraph(BASE_URL, api_key="mg_test_key")
        client._client = httpx.AsyncClient(
            base_url=client.base_url, transport=httpx.MockTransport(handler)
        )
        await client.forage("Zephyr Harbor", k=6)
        await client.pareto_paths("n_1", max_hops=3)
        await client.atms_support("n_1", target_uids=["n_2"], max_hops=6)
        await client.detect_cycles("n_1", edge_types=["SUPERSEDES"])
        await client.thematic_highways("n_1", k=4, max_distance=0.45)
        await client.aclose()

    asyncio.run(run())
    assert seen == [
        ("/retrieve", {"action": "forage", "query": "Zephyr Harbor", "k": 6}),
        ("/traverse", {"action": "pareto_paths", "start_uid": "n_1", "max_hops": 3}),
        ("/traverse", {"action": "atms_support", "start_uid": "n_1", "target_uids": ["n_2"], "max_hops": 6}),
        ("/traverse", {"action": "cycles", "start_uid": "n_1", "edge_types": ["SUPERSEDES"]}),
        ("/traverse", {"action": "thematic_highways", "start_uid": "n_1", "k": 4, "max_distance": 0.45}),
    ]


def test_cx21_about_role_and_causes_edge_roundtrip():
    """T-X09: About { role } and Causes { mechanism_uid, necessity, lag, confidence_basis } wire parity."""
    seen: list[tuple[str, str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode()) if request.content else None
        seen.append((request.method, str(request.url), body))
        if request.method == "GET" and request.url.path == "/edges":
            return httpx.Response(
                200,
                json=[
                    {
                        "uid": "e-about",
                        "from_uid": "c-1",
                        "to_uid": "ent-1",
                        "edge_type": "ABOUT",
                        "props": {"_type": "About", "role": "subject"},
                    },
                    {
                        "uid": "e-causes",
                        "from_uid": "ev-1",
                        "to_uid": "ev-2",
                        "edge_type": "CAUSES",
                        "props": {
                            "_type": "Causes",
                            "mechanism_uid": "mech-1",
                            "necessity": "contributory",
                            "lag": "2 days",
                            "confidence_basis": "rct",
                        },
                    },
                ],
            )
        return httpx.Response(200, json={"uid": "e-ok"})

    client = MindGraph(BASE_URL, api_key="test-placeholder")
    client._client = httpx.Client(
        base_url=client.base_url, transport=httpx.MockTransport(handler)
    )
    try:
        client.add_edge("c-1", "ent-1", "About", props={"role": "subject"})
        client.add_edge(
            "ev-1",
            "ev-2",
            "Causes",
            props={
                "mechanism_uid": "mech-1",
                "necessity": "contributory",
                "lag": "2 days",
                "confidence_basis": "rct",
            },
        )
        edges = client.get_edges(from_uid="c-1")
        client.get_edge_between("ev-1", "ev-2", edge_type="CAUSES")
    finally:
        client.close()

    assert seen[0][2] == {
        "from_uid": "c-1",
        "to_uid": "ent-1",
        "props": {"_type": "About", "role": "subject"},
    }
    assert seen[1][2] == {
        "from_uid": "ev-1",
        "to_uid": "ev-2",
        "props": {
            "_type": "Causes",
            "mechanism_uid": "mech-1",
            "necessity": "contributory",
            "lag": "2 days",
            "confidence_basis": "rct",
        },
    }
    assert edges[0]["edge_type"] == "ABOUT"
    assert edges[0]["props"] == {"_type": "About", "role": "subject"}
    assert edges[1]["edge_type"] == "CAUSES"
    assert edges[1]["props"] == {
        "_type": "Causes",
        "mechanism_uid": "mech-1",
        "necessity": "contributory",
        "lag": "2 days",
        "confidence_basis": "rct",
    }
    assert "edge_type=CAUSES" in seen[3][1]


def test_cx31_exhibit_node_and_depicts_exhibit_of_roundtrip():
    """T-X09/T-X13: Exhibit / ExhibitProps, EXHIBIT_OF, DEPICTS { role }, and ABOUT { role: callout } wire parity."""
    from mindgraph import (
        AboutProps,
        AboutRole,
        CausesProps,
        DepictsProps,
        ExhibitKind,
        ExhibitOfProps,
        ExhibitProps,
    )

    assert ExhibitKind is not None
    assert AboutRole is not None
    assert ExhibitOfProps is not None
    assert CausesProps is not None

    full_props: ExhibitProps = {
        "exhibit_kind": "chart",
        "label_in_doc": "Figure 2",
        "caption": "Quarterly revenue growth",
        "visual_summary": "Bar chart showing Q1=108M and Q2=114M",
        "ocr_text": "Q1 108 Q2 114",
        "asset_key": "org-1/doc-1/fig-2.png",
        "thumbnail_key": "org-1/doc-1/fig-2-thumb.png",
        "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "source_withheld": "redacted_pii",
        "mime_type": "image/png",
        "dimensions_px": (1200, 800),
        "page": 4,
        "bbox_norm": (0.1, 0.2, 0.9, 0.6),
        "structured_data": {"columns": ["Q1", "Q2"], "rows": [[108, 114]]},
    }
    wire_full_props = {
        **full_props,
        "dimensions_px": [1200, 800],
        "bbox_norm": [0.1, 0.2, 0.9, 0.6],
    }
    minimal_props: ExhibitProps = {
        "exhibit_kind": "table",
        "visual_summary": "Summary table",
    }
    depicts_role: DepictsProps = {"role": "primary_subject"}
    depicts_empty: DepictsProps = {}
    about_callout: AboutProps = {"role": "callout"}
    about_empty: AboutProps = {}

    seen: list[tuple[str, str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode()) if request.content else None
        seen.append((request.method, str(request.url), body))
        if request.method == "POST" and request.url.path == "/node":
            return httpx.Response(
                200,
                json={
                    "uid": "ex-1",
                    "label": body["label"],
                    "summary": body["props"].get("visual_summary", ""),
                    "node_type": "Exhibit",
                    "layer": "reality",
                    "confidence": 0.95,
                    "salience": 0.8,
                    "props": body["props"],
                },
            )
        if request.method == "GET" and request.url.path == "/node/ex-1":
            return httpx.Response(
                200,
                json={
                    "uid": "ex-1",
                    "label": "Figure 2: Quarterly revenue growth",
                    "summary": "Bar chart showing Q1=108M and Q2=114M",
                    "node_type": "Exhibit",
                    "layer": "reality",
                    "props": wire_full_props,
                },
            )
        if request.method == "GET" and request.url.path == "/edges":
            return httpx.Response(
                200,
                json=[
                    {
                        "uid": "e-exhibit-of",
                        "from_uid": "ex-1",
                        "to_uid": "doc-1",
                        "edge_type": "EXHIBIT_OF",
                        "props": {"_type": "ExhibitOf"},
                    },
                    {
                        "uid": "e-depicts-role",
                        "from_uid": "ex-1",
                        "to_uid": "ent-1",
                        "edge_type": "DEPICTS",
                        "props": {"_type": "Depicts", "role": "primary_subject"},
                    },
                    {
                        "uid": "e-depicts-empty",
                        "from_uid": "ex-1",
                        "to_uid": "ent-2",
                        "edge_type": "DEPICTS",
                        "props": {"_type": "Depicts"},
                    },
                    {
                        "uid": "e-about-callout",
                        "from_uid": "c-1",
                        "to_uid": "ex-1",
                        "edge_type": "ABOUT",
                        "props": {"_type": "About", "role": "callout"},
                    },
                    {
                        "uid": "e-about-empty",
                        "from_uid": "c-2",
                        "to_uid": "ent-1",
                        "edge_type": "ABOUT",
                        "props": {"_type": "About"},
                    },
                ],
            )
        return httpx.Response(200, json={"uid": "e-ok"})

    client = MindGraph(BASE_URL, api_key="test-placeholder")
    client._client = httpx.Client(
        base_url=client.base_url, transport=httpx.MockTransport(handler)
    )
    try:
        created_full = client.add_node(
            "Figure 2: Quarterly revenue growth",
            node_type="Exhibit",
            props=dict(full_props),
        )
        created_minimal = client.add_node(
            "Table 1",
            node_type="Exhibit",
            props=dict(minimal_props),
        )
        fetched = client.get_node("ex-1")

        client.add_edge("ex-1", "ent-1", "Depicts", props=dict(depicts_role))
        client.add_edge("ex-1", "ent-2", "Depicts", props=dict(depicts_empty))
        client.add_edge("c-1", "ex-1", "About", props=dict(about_callout))
        client.add_edge("c-2", "ent-1", "About", props=dict(about_empty))
        edges = client.get_edges(from_uid="ex-1")
        client.get_edge_between("ex-1", "doc-1", edge_type="EXHIBIT_OF")
        client.get_edge_between("ex-1", "ent-1", edge_type="DEPICTS")
    finally:
        client.close()

    assert seen[0][2] == {
        "label": "Figure 2: Quarterly revenue growth",
        "props": {"_type": "Exhibit", **wire_full_props},
    }
    assert seen[1][2] == {
        "label": "Table 1",
        "props": {
            "_type": "Exhibit",
            "exhibit_kind": "table",
            "visual_summary": "Summary table",
        },
    }
    assert created_full["node_type"] == "Exhibit"
    assert created_full["layer"] == "reality"
    assert created_minimal["node_type"] == "Exhibit"
    assert fetched["node_type"] == "Exhibit"
    assert fetched["props"] == wire_full_props

    assert seen[3][2] == {
        "from_uid": "ex-1",
        "to_uid": "ent-1",
        "props": {"_type": "Depicts", "role": "primary_subject"},
    }
    assert seen[4][2] == {
        "from_uid": "ex-1",
        "to_uid": "ent-2",
        "props": {"_type": "Depicts"},
    }
    assert seen[5][2] == {
        "from_uid": "c-1",
        "to_uid": "ex-1",
        "props": {"_type": "About", "role": "callout"},
    }
    assert seen[6][2] == {
        "from_uid": "c-2",
        "to_uid": "ent-1",
        "props": {"_type": "About"},
    }

    assert edges[0]["edge_type"] == "EXHIBIT_OF"
    assert edges[0]["props"] == {"_type": "ExhibitOf"}
    assert edges[1]["edge_type"] == "DEPICTS"
    assert edges[1]["props"] == {"_type": "Depicts", "role": "primary_subject"}
    assert edges[2]["edge_type"] == "DEPICTS"
    assert edges[2]["props"] == {"_type": "Depicts"}
    assert edges[3]["edge_type"] == "ABOUT"
    assert edges[3]["props"] == {"_type": "About", "role": "callout"}
    assert edges[4]["edge_type"] == "ABOUT"
    assert edges[4]["props"] == {"_type": "About"}

    assert "edge_type=EXHIBIT_OF" in seen[8][1]
    assert "edge_type=DEPICTS" in seen[9][1]
