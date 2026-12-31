"""Offline unit tests for governed skill and ontology snapshot/batch/relation methods."""

from __future__ import annotations

import inspect
import json
from typing import Any

import httpx
import pytest

from mindgraph import AsyncMindGraph, MindGraph
from mindgraph._retry import can_retry_request

BASE_URL = "https://api.mindgraph.test"


class Recorder:
    """Captures outgoing requests for offline sync and async MockTransport tests."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict[str, Any]]] = []

    def record(self, request: httpx.Request) -> None:
        body = json.loads(request.content.decode()) if request.content else {}
        self.requests.append((request.method, request.url.path, body))

    @property
    def last(self) -> tuple[str, str, dict[str, Any]]:
        assert self.requests, "expected at least one captured request"
        return self.requests[-1]


def make_sync_client(recorder: Recorder, response_json: Any = None) -> MindGraph:
    def handler(request: httpx.Request) -> httpx.Response:
        recorder.record(request)
        return httpx.Response(200, json={"ok": True} if response_json is None else response_json)

    client = MindGraph(BASE_URL, api_key="mg_test_key")
    client._client.close()
    client._client = httpx.Client(
        base_url=client.base_url,
        headers={"Content-Type": "application/json"},
        transport=httpx.MockTransport(handler),
    )
    return client


def make_async_client(recorder: Recorder, response_json: Any = None) -> AsyncMindGraph:
    async def handler(request: httpx.Request) -> httpx.Response:
        recorder.record(request)
        return httpx.Response(200, json={"ok": True} if response_json is None else response_json)

    client = AsyncMindGraph(BASE_URL, api_key="mg_test_key")
    client._client = httpx.AsyncClient(
        base_url=client.base_url,
        headers={"Content-Type": "application/json"},
        transport=httpx.MockTransport(handler),
    )
    return client


# ---------------------------------------------------------------------------
# Sync/Async signature parity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "method_name",
    [
        "create_skill",
        "update_skill",
        "set_skill_status",
        "get_skill",
        "list_skills",
        "ontology_snapshot",
        "create_domain_objects_batch",
        "create_domain_relation",
    ],
)
def test_sync_and_async_signature_parity(method_name: str) -> None:
    sync_sig = inspect.signature(getattr(MindGraph, method_name))
    async_sig = inspect.signature(getattr(AsyncMindGraph, method_name))
    assert sync_sig == async_sig
    assert inspect.iscoroutinefunction(getattr(AsyncMindGraph, method_name))


# ---------------------------------------------------------------------------
# Governed Skills — Sync (MindGraph)
# ---------------------------------------------------------------------------


def test_sync_create_skill_minimal_and_full_payloads() -> None:
    rec = Recorder()
    with make_sync_client(rec, response_json={"uid": "skill-1", "status": "candidate"}) as client:
        res = client.create_skill(
            name="parser-recovery",
            description="Recover a parser after malformed input.",
            content="# Parser recovery\n\nNormalize, then retry.",
        )
        assert res["uid"] == "skill-1"
        assert rec.last == (
            "POST",
            "/action/skill",
            {
                "action": "create",
                "name": "parser-recovery",
                "description": "Recover a parser after malformed input.",
                "content": "# Parser recovery\n\nNormalize, then retry.",
                "skill_source": "authored",
            },
        )
        assert can_retry_request("POST", "/action/skill", rec.last[2]) is False

        client.create_skill(
            name="imported-skill",
            description="Imported procedure",
            content="# Imported\n\nStep 1.",
            skill_source="imported",
            summary="Short summary",
            space_uid="space-1",
            step_uses=[],
            agent_id="agent-7",
            license="MIT",
            import_origin="repo/skills/imported.md",
            ignored_none=None,
            action="clobber_attempt",
        )
        assert rec.last == (
            "POST",
            "/action/skill",
            {
                "action": "create",
                "name": "imported-skill",
                "description": "Imported procedure",
                "content": "# Imported\n\nStep 1.",
                "skill_source": "imported",
                "summary": "Short summary",
                "space_uid": "space-1",
                "step_uses": [],
                "agent_id": "agent-7",
                "license": "MIT",
                "import_origin": "repo/skills/imported.md",
            },
        )


def test_sync_update_skill_minimal_and_full_payloads() -> None:
    rec = Recorder()
    with make_sync_client(rec, response_json={"uid": "skill-1", "version": 2}) as client:
        client.update_skill("skill-1")
        assert rec.last == ("POST", "/action/skill", {"action": "update", "uid": "skill-1"})
        assert can_retry_request("POST", "/action/skill", rec.last[2]) is False

        client.update_skill(
            "skill-1",
            description="Refined description",
            content="# Updated",
            summary="Updated summary",
            step_uses=["tool.a", "tool.b"],
            expected_content_hash="sha256:abc",
            agent_id="agent-1",
            license="Apache-2.0",
            extra_none=None,
            action="clobber",
        )
        assert rec.last == (
            "POST",
            "/action/skill",
            {
                "action": "update",
                "uid": "skill-1",
                "description": "Refined description",
                "content": "# Updated",
                "summary": "Updated summary",
                "step_uses": ["tool.a", "tool.b"],
                "expected_content_hash": "sha256:abc",
                "agent_id": "agent-1",
                "license": "Apache-2.0",
            },
        )


def test_sync_set_skill_status_minimal_and_full_payloads() -> None:
    rec = Recorder()
    with make_sync_client(rec, response_json={"uid": "skill-1", "status": "published"}) as client:
        client.set_skill_status("skill-1", status="published")
        assert rec.last == (
            "POST",
            "/action/skill",
            {"action": "set_status", "uid": "skill-1", "status": "published"},
        )
        assert can_retry_request("POST", "/action/skill", rec.last[2]) is False

        client.set_skill_status(
            "skill-1",
            status="deprecated",
            expected_content_hash="sha256:def",
            status_reason="Superseded by v2",
            agent_id="reviewer-1",
            review_ticket="REV-42",
            ignored=None,
        )
        assert rec.last == (
            "POST",
            "/action/skill",
            {
                "action": "set_status",
                "uid": "skill-1",
                "status": "deprecated",
                "expected_content_hash": "sha256:def",
                "status_reason": "Superseded by v2",
                "agent_id": "reviewer-1",
                "review_ticket": "REV-42",
            },
        )


def test_sync_get_skill_validation_and_payloads() -> None:
    rec = Recorder()
    with make_sync_client(rec, response_json={"uid": "skill-1", "name": "triage"}) as client:
        with pytest.raises(ValueError, match="uid or name"):
            client.get_skill()
        with pytest.raises(ValueError, match="uid or name"):
            client.get_skill(uid="", name="")
        with pytest.raises(ValueError, match="uid or name"):
            client.get_skill(space_uid="space-1")
        assert rec.requests == []

        client.get_skill(uid="skill-1")
        assert rec.last == ("POST", "/action/skill", {"action": "get", "uid": "skill-1"})
        assert can_retry_request("POST", "/action/skill", rec.last[2]) is True

        client.get_skill(name="triage", space_uid="space-1")
        assert rec.last == (
            "POST",
            "/action/skill",
            {"action": "get", "name": "triage", "space_uid": "space-1"},
        )


def test_sync_list_skills_minimal_and_full_payloads() -> None:
    rec = Recorder()
    with make_sync_client(rec, response_json={"items": []}) as client:
        client.list_skills()
        assert rec.last == ("POST", "/action/skill", {"action": "list"})
        assert can_retry_request("POST", "/action/skill", rec.last[2]) is True

        client.list_skills(status="published", granted_to="agent-1", limit=0, offset=0)
        assert rec.last == (
            "POST",
            "/action/skill",
            {
                "action": "list",
                "status": "published",
                "granted_to": "agent-1",
                "limit": 0,
                "offset": 0,
            },
        )


# ---------------------------------------------------------------------------
# Governed Skills — Async (AsyncMindGraph)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_async_skill_methods_match_sync_wire_shape() -> None:
    rec = Recorder()
    async with make_async_client(rec, response_json={"uid": "skill-1"}) as client:
        await client.create_skill(
            name="async-skill",
            description="Async desc",
            content="# Async",
            summary="Async summary",
            space_uid="space-2",
            step_uses=["tool.x"],
            agent_id="agent-2",
            license="MIT",
            unused=None,
        )
        assert rec.last == (
            "POST",
            "/action/skill",
            {
                "action": "create",
                "name": "async-skill",
                "description": "Async desc",
                "content": "# Async",
                "skill_source": "authored",
                "summary": "Async summary",
                "space_uid": "space-2",
                "step_uses": ["tool.x"],
                "agent_id": "agent-2",
                "license": "MIT",
            },
        )

        await client.update_skill(
            "skill-1",
            content="# Revised",
            expected_content_hash="sha256:123",
        )
        assert rec.last == (
            "POST",
            "/action/skill",
            {
                "action": "update",
                "uid": "skill-1",
                "content": "# Revised",
                "expected_content_hash": "sha256:123",
            },
        )

        await client.set_skill_status(
            "skill-1",
            status="published",
            expected_content_hash="sha256:456",
            status_reason="Approved",
            agent_id="admin-1",
        )
        assert rec.last == (
            "POST",
            "/action/skill",
            {
                "action": "set_status",
                "uid": "skill-1",
                "status": "published",
                "expected_content_hash": "sha256:456",
                "status_reason": "Approved",
                "agent_id": "admin-1",
            },
        )

        before_err_count = len(rec.requests)
        with pytest.raises(ValueError, match="uid or name"):
            await client.get_skill()
        assert len(rec.requests) == before_err_count

        await client.get_skill(name="async-skill", space_uid="space-2")
        assert rec.last == (
            "POST",
            "/action/skill",
            {"action": "get", "name": "async-skill", "space_uid": "space-2"},
        )

        await client.list_skills(status="candidate", granted_to="agent-2", limit=25, offset=5)
        assert rec.last == (
            "POST",
            "/action/skill",
            {
                "action": "list",
                "status": "candidate",
                "granted_to": "agent-2",
                "limit": 25,
                "offset": 5,
            },
        )


# ---------------------------------------------------------------------------
# Ontology Snapshot, Batch Write & Relations — Sync (MindGraph)
# ---------------------------------------------------------------------------


def test_sync_ontology_snapshot_defaults_and_full_payload() -> None:
    rec = Recorder()
    payload = {
        "schema_id": "schema-1",
        "head_revision": 42,
        "tombstone_generation": 3,
        "live_count": 42,
        "since_revision": 0,
        "returned_count": 0,
        "has_more": False,
        "objects": [],
        "relations": [],
    }
    with make_sync_client(rec, response_json=payload) as client:
        res = client.ontology_snapshot("schema-1")
        assert res == payload
        assert rec.last == (
            "POST",
            "/v1/ontology/snapshot",
            {
                "schema_id": "schema-1",
                "fail_closed_on_tombstone": False,
                "include_relations": True,
            },
        )
        assert can_retry_request("POST", "/v1/ontology/snapshot", rec.last[2]) is True
        assert can_retry_request("POST", "/ontology/snapshot", rec.last[2]) is True

        client.ontology_snapshot(
            "schema-1",
            project_uid="proj-1",
            object_types=["SensorRecord", "RobotRecord"],
            since_revision=0,
            expected_tombstone_generation=0,
            fail_closed_on_tombstone=True,
            recorded_us_lte=1700000000000000,
            include_relations=False,
            clearance_tier="restricted",
            limit=500,
        )
        assert rec.last == (
            "POST",
            "/v1/ontology/snapshot",
            {
                "schema_id": "schema-1",
                "project_uid": "proj-1",
                "object_types": ["SensorRecord", "RobotRecord"],
                "since_revision": 0,
                "expected_tombstone_generation": 0,
                "fail_closed_on_tombstone": True,
                "recorded_us_lte": 1700000000000000,
                "include_relations": False,
                "clearance_tier": "restricted",
                "limit": 500,
            },
        )


def test_sync_create_domain_objects_batch_validation_and_payloads() -> None:
    rec = Recorder()
    with make_sync_client(
        rec,
        response_json={
            "schema_id": "schema-1",
            "head_revision": 2,
            "tombstone_generation": 0,
            "created": [
                {"uid": "o-1", "revision": 1, "created": True, "object_type": "RobotRecord"}
            ],
        },
    ) as client:
        with pytest.raises(ValueError, match="non-empty"):
            client.create_domain_objects_batch(schema_id="schema-1", objects=[])
        assert rec.requests == []

        objs = [
            {"object_type": "RobotRecord", "canonical_name": "bot-1", "fields": {"site": "A"}},
            {"object_type": "RobotRecord", "canonical_name": "bot-2", "fields": {"site": "A"}},
        ]
        res = client.create_domain_objects_batch(schema_id="schema-1", objects=objs)
        assert res["tombstone_generation"] == 0
        assert rec.last == (
            "POST",
            "/v1/ontology/objects/batch",
            {"schema_id": "schema-1", "objects": objs},
        )
        assert can_retry_request("POST", "/v1/ontology/objects/batch", rec.last[2]) is False

        client.create_domain_objects_batch(
            schema_id="schema-1",
            objects=objs,
            project_uid="proj-1",
            reason="Initial bootstrap",
        )
        assert rec.last == (
            "POST",
            "/v1/ontology/objects/batch",
            {
                "schema_id": "schema-1",
                "objects": objs,
                "project_uid": "proj-1",
                "reason": "Initial bootstrap",
            },
        )


def test_sync_create_domain_relation_minimal_and_full_payloads() -> None:
    rec = Recorder()
    with make_sync_client(rec, response_json={"uid": "rel-1"}) as client:
        res = client.create_domain_relation(
            schema_id="schema-1",
            relation_type="PHYSICAL_CONNECTION",
            from_uid="node-a",
            to_uid="node-b",
        )
        assert res["uid"] == "rel-1"
        assert rec.last == (
            "POST",
            "/v1/ontology/relations",
            {
                "schema_id": "schema-1",
                "relation_type": "PHYSICAL_CONNECTION",
                "from_uid": "node-a",
                "to_uid": "node-b",
            },
        )
        assert can_retry_request("POST", "/v1/ontology/relations", rec.last[2]) is False

        client.create_domain_relation(
            schema_id="schema-1",
            relation_type="OBSERVED_TRANSFER",
            from_uid="node-a",
            to_uid="node-b",
            fields={},
            confidence=0.0,
            project_uid="proj-1",
            weight=0.75,
            ignored=None,
            from_uid_extra="kept",
        )
        assert rec.last == (
            "POST",
            "/v1/ontology/relations",
            {
                "schema_id": "schema-1",
                "relation_type": "OBSERVED_TRANSFER",
                "from_uid": "node-a",
                "to_uid": "node-b",
                "fields": {},
                "confidence": 0.0,
                "project_uid": "proj-1",
                "weight": 0.75,
                "from_uid_extra": "kept",
            },
        )


# ---------------------------------------------------------------------------
# Ontology Snapshot, Batch Write & Relations — Async (AsyncMindGraph)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_async_ontology_snapshot_batch_and_relation_match_sync() -> None:
    rec = Recorder()
    async with make_async_client(rec, response_json={"ok": True}) as client:
        await client.ontology_snapshot(
            "schema-2",
            project_uid="proj-2",
            object_types=[],
            since_revision=10,
            expected_tombstone_generation=2,
            fail_closed_on_tombstone=True,
            recorded_us_lte=0,
            include_relations=False,
            clearance_tier="internal",
            limit=0,
        )
        assert rec.last == (
            "POST",
            "/v1/ontology/snapshot",
            {
                "schema_id": "schema-2",
                "project_uid": "proj-2",
                "object_types": [],
                "since_revision": 10,
                "expected_tombstone_generation": 2,
                "fail_closed_on_tombstone": True,
                "recorded_us_lte": 0,
                "include_relations": False,
                "clearance_tier": "internal",
                "limit": 0,
            },
        )

        before_err_count = len(rec.requests)
        with pytest.raises(ValueError, match="non-empty"):
            await client.create_domain_objects_batch(schema_id="schema-2", objects=[])
        assert len(rec.requests) == before_err_count

        objs = [{"object_type": "Site", "canonical_name": "site-east"}]
        await client.create_domain_objects_batch(
            schema_id="schema-2",
            objects=objs,
            project_uid="proj-2",
            reason="Sync flush",
        )
        assert rec.last == (
            "POST",
            "/v1/ontology/objects/batch",
            {
                "schema_id": "schema-2",
                "objects": objs,
                "project_uid": "proj-2",
                "reason": "Sync flush",
            },
        )

        await client.create_domain_relation(
            schema_id="schema-2",
            relation_type="PLANNED_FLOW",
            from_uid="u-1",
            to_uid="u-2",
            fields={"priority": 1},
            confidence=0.9,
            project_uid="proj-2",
            weight=1.0,
            omitted=None,
        )
        assert rec.last == (
            "POST",
            "/v1/ontology/relations",
            {
                "schema_id": "schema-2",
                "relation_type": "PLANNED_FLOW",
                "from_uid": "u-1",
                "to_uid": "u-2",
                "fields": {"priority": 1},
                "confidence": 0.9,
                "project_uid": "proj-2",
                "weight": 1.0,
            },
        )


def test_ontology_snapshot_retries_transient_503(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0
    sleeps: list[float] = []
    monkeypatch.setattr("mindgraph.client.time.sleep", sleeps.append)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(503, json={"code": "query_admission_busy", "retriable": True})
        return httpx.Response(
            200,
            json={
                "schema_id": "schema-1",
                "head_revision": 1,
                "tombstone_generation": 0,
                "since_revision": 0,
                "returned_count": 0,
                "has_more": False,
                "objects": [],
                "relations": [],
            },
        )

    client = MindGraph(BASE_URL, api_key="mg_test_key")
    client._client.close()
    client._client = httpx.Client(
        base_url=client.base_url,
        headers={"Content-Type": "application/json"},
        transport=httpx.MockTransport(handler),
    )
    try:
        res = client.ontology_snapshot("schema-1")
    finally:
        client.close()

    assert calls == 2
    assert len(sleeps) == 1
    assert res["head_revision"] == 1
