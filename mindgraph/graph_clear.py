"""Cloud graph-clear receipts. A failed operation may still have removed data."""

from __future__ import annotations

from typing import Any, Literal, Optional, TypedDict, cast

import httpx

from ._errors import MindGraphError


class GraphClearResult(TypedDict):
    cleared: bool
    nodes_removed: int
    edges_removed: int
    embeddings_reconfigured: Optional[bool]


class GraphClearJob(TypedDict):
    id: str
    org_id: str
    status: Literal["running", "completed", "failed", "interrupted"]
    started_at: str
    finished_at: Optional[str]
    result: Optional[GraphClearResult]
    error: Optional[str]


def clear_error(message: str, code: str, status: int = 0) -> MindGraphError:
    return MindGraphError(message, status, {"code": code, "retriable": False})


def _valid_result(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and value.get("cleared") is True
        and all(type(value.get(k)) is int and value[k] >= 0 for k in ("nodes_removed", "edges_removed"))
        and "embeddings_reconfigured" in value
        and (value["embeddings_reconfigured"] is None or isinstance(value["embeddings_reconfigured"], bool))
    )


def graph_clear_job(
    response: Any, status: int, expected_org: Optional[str] = None,
    expected_id: Optional[str] = None, *, previous_id: Optional[str] = None,
) -> Optional[GraphClearJob]:
    job = response.get("job", False) if isinstance(response, dict) else False
    if job is None and status == 200 and expected_id is None:
        return None
    if (
        not isinstance(job, dict)
        or not all(isinstance(job.get(k), str) and job[k] for k in ("id", "org_id", "started_at"))
        or job.get("status") not in ("running", "completed", "failed", "interrupted")
        or not all(k in job and (job[k] is None or isinstance(job[k], str)) for k in ("finished_at", "error"))
        or "result" not in job
        or (job["result"] is not None and not _valid_result(job["result"]))
        or (status == 202 and (job["status"] != "running" or job["id"] == previous_id))
        or (job["status"] == "running" and any(job[k] is not None for k in ("finished_at", "result", "error")))
        or (job["status"] == "completed" and (
            not job["finished_at"] or job["error"] is not None or
            not job["result"] or job["result"]["embeddings_reconfigured"] is False
        ))
    ):
        raise clear_error("Cannot verify graph clear receipt. Check status before taking further action.",
                          "invalid_clear_receipt", status)
    if ((expected_org is not None and job["org_id"] != expected_org)
            or (expected_id is not None and job["id"] != expected_id)):
        raise clear_error("The latest clear belongs to another organization or job.",
                          "clear_receipt_mismatch", status)
    return cast(GraphClearJob, job)


def clear_response(response: httpx.Response, expected_status: int) -> Any:
    if response.status_code == expected_status:
        try:
            return response.json()
        except (ValueError, UnicodeError):
            pass
    raise clear_error("Unexpected clear response. Check status before taking further action.",
                      "invalid_clear_receipt", response.status_code)


def confirm_clear(org: str, acknowledgement: bool, selected: Optional[str]) -> None:
    if acknowledgement is not True or not isinstance(org, str) or not org.strip():
        raise ValueError("Graph clear requires explicit acknowledgement and expected_org_id")
    if selected and selected != org:
        raise clear_error("Selected organization differs from expected_org_id", "clear_org_mismatch")


def clear_request(prior_response: Any, org: str) -> tuple[dict[str, Any], Optional[str]]:
    # A server predating the receipt endpoint can ignore the background flag.
    prior = graph_clear_job(prior_response, 200, org)
    if prior and prior["status"] == "running":
        raise clear_error("A graph clear is already running", "clear_in_progress")
    body = {"acknowledge_irreversible": True, "expected_org_id": org, "background": True}
    return body, prior["id"] if prior else None
