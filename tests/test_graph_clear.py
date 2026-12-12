"""Owner-confirmed Cloud clear. All HTTP requests use an in-memory transport."""

from __future__ import annotations

import json

import httpx
import pytest

from mindgraph import AsyncMindGraph, MindGraph, MindGraphError

CONFIRM = {"expected_org_id": "a", "acknowledge_irreversible": True}
JOB = {
    "id": "job1", "org_id": "a", "status": "running", "started_at": "2026-12-01T10:00:00Z",
    "finished_at": None, "error": None, "result": None,
}
RESULT = {"cleared": True, "nodes_removed": 5, "edges_removed": 3, "embeddings_reconfigured": True}


def transport(*responses):
    queued = iter(responses)
    requests = []

    def respond(request):
        requests.append(request)
        response = next(queued)
        if isinstance(response, Exception):
            raise response
        return response

    return httpx.MockTransport(respond), requests


def client(*responses):
    mock, requests = transport(*responses)
    sdk = MindGraph("https://example.invalid", jwt="owner", org_id="a")
    headers = sdk._client.headers
    sdk.close()
    sdk._client = httpx.Client(base_url=sdk.base_url, headers=headers, transport=mock)
    return sdk, requests


def test_preflight_write_and_poll():
    completed = {**JOB, "status": "completed", "finished_at": "2026-12-01T10:01:00Z", "result": RESULT}
    sdk, requests = client(
        httpx.Response(200, json={"job": None}),
        httpx.Response(202, json={"job": JOB}),
        httpx.Response(200, json={"job": completed}),
    )
    with sdk:
        started = sdk.start_graph_clear(**CONFIRM)
        assert started == JOB
        assert sdk.get_graph_clear(started) == completed
    assert [(r.method, r.url.path) for r in requests] == [
        ("GET", "/v1/graph-clear"), ("POST", "/clear"), ("GET", "/v1/graph-clear"),
    ]
    assert requests[1].headers["X-MindGraph-Org"] == "a"
    assert requests[1].headers["Authorization"] == "Bearer owner"
    assert json.loads(requests[1].content) == {**CONFIRM, "background": True}


def test_requires_explicit_acknowledgement_and_matching_org():
    sdk, requests = client()
    with sdk:
        for value in (False, 1, "true", None):
            with pytest.raises(ValueError):
                sdk.start_graph_clear(expected_org_id="a", acknowledge_irreversible=value)
        with pytest.raises(ValueError):
            sdk.start_graph_clear(expected_org_id=" ", acknowledge_irreversible=True)
        with pytest.raises(MindGraphError, match="organization"):
            sdk.start_graph_clear(expected_org_id="b", acknowledge_irreversible=True)
    assert not requests


@pytest.mark.parametrize("response", [
    httpx.Response(404), httpx.Response(403), httpx.Response(202, json={"job": None}),
    httpx.Response(200, json={}), httpx.Response(200, text="html"),
    httpx.Response(200, json={"job": JOB}),
    httpx.Response(200, json={"job": {**JOB, "status": "interrupted", "org_id": "b"}}),
    httpx.Response(200, json={"job": {**JOB, "status": "completed", "result": {**RESULT, "nodes_removed": -1}}}),
])
def test_preflight_fails_without_writing(response):
    sdk, requests = client(response)
    with sdk, pytest.raises(MindGraphError):
        sdk.start_graph_clear(**CONFIRM)
    assert [r.method for r in requests] == ["GET"]


@pytest.mark.parametrize("response", [
    httpx.Response(200, json={"job": JOB}), httpx.Response(202, json={"job": None}),
    httpx.Response(202, json={"job": {**JOB, "org_id": "b"}}),
    httpx.Response(503, json={"retriable": True}), httpx.Response(403), httpx.Response(409),
    httpx.Response(307, headers={"Location": "/clear"}), httpx.Response(202, text="bad json"),
    httpx.ReadTimeout("lost reply"),
])
def test_uncertain_write_never_replayed(response):
    sdk, requests = client(httpx.Response(200, json={"job": None}), response)
    with sdk, pytest.raises((MindGraphError, httpx.ReadTimeout)):
        sdk.start_graph_clear(**CONFIRM)
    assert [r.method for r in requests] == ["GET", "POST"]


def test_failed_job_preserves_partial_result_and_poll_pins_job():
    failed = {**JOB, "status": "failed", "error": "setup failed",
              "result": {**RESULT, "embeddings_reconfigured": False}}
    sdk, _ = client(
        httpx.Response(200, json={"job": failed}),
        httpx.Response(200, json={"job": {**JOB, "id": "other"}}),
        httpx.Response(200, json={"job": None}), httpx.Response(200, json={"job": None}),
    )
    with sdk:
        assert sdk.get_graph_clear(JOB) == failed
        for code in ("clear_receipt_mismatch", "invalid_clear_receipt"):
            with pytest.raises(MindGraphError) as err:
                sdk.get_graph_clear(JOB)
            assert err.value.code == code
            assert err.value.retriable is False
        assert sdk.get_graph_clear() is None


def test_standalone_clear_does_not_add_cloud_acknowledgement():
    sdk, requests = client(httpx.Response(200, json=RESULT))
    with sdk:
        assert sdk.clear_graph() == RESULT
    assert json.loads(requests[0].content) == {}


@pytest.mark.asyncio
async def test_async_start_and_status():
    interrupted = {**JOB, "status": "interrupted", "error": "uncertain"}
    mock, requests = transport(
        httpx.Response(200, json={"job": None}),
        httpx.Response(202, json={"job": JOB}),
        httpx.Response(200, json={"job": interrupted}),
        httpx.Response(200, json={"job": None}),
        httpx.Response(503, json={"retriable": True}),
    )
    async with AsyncMindGraph("https://example.invalid", jwt="owner", org_id="a") as sdk:
        headers = sdk._client.headers
        await sdk.aclose()
        sdk._client = httpx.AsyncClient(base_url=sdk.base_url, headers=headers, transport=mock)
        with pytest.raises(ValueError):
            await sdk.start_graph_clear(expected_org_id="a", acknowledge_irreversible=False)
        started = await sdk.start_graph_clear(**CONFIRM)
        assert started == JOB
        assert await sdk.get_graph_clear(started) == interrupted
        with pytest.raises(MindGraphError):
            await sdk.start_graph_clear(**CONFIRM)
    assert [r.method for r in requests] == ["GET", "POST", "GET", "GET", "POST"]
    assert json.loads(requests[1].content) == {**CONFIRM, "background": True}


@pytest.mark.parametrize("accepted", [
    JOB, {**JOB, "id": "job2", "result": RESULT},
    {**JOB, "id": "job2", "status": "completed", "result": RESULT, "finished_at": "2026-12-01T10:01:00Z"},
])
def test_must_accept_a_new_running_job(accepted):
    previous = {**JOB, "status": "completed", "result": RESULT, "finished_at": "2026-12-01T10:01:00Z"}
    sdk, requests = client(httpx.Response(200, json={"job": previous}), httpx.Response(202, json={"job": accepted}))
    with sdk, pytest.raises(MindGraphError) as err:
        sdk.start_graph_clear(**CONFIRM)
    assert err.value.code == "invalid_clear_receipt"
    assert [r.method for r in requests] == ["GET", "POST"]
