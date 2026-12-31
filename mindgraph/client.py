"""MindGraph Python client for the MindGraph Cloud API."""

from __future__ import annotations

import asyncio
import math
import threading
import time
from copy import deepcopy
from typing import Any, Dict, List, Literal, Optional, Tuple, TypedDict, Union, overload
from urllib.parse import quote

import httpx

from ._errors import MindGraphError
from .graph_clear import GraphClearJob, clear_request, clear_response, confirm_clear, graph_clear_job
from ._retry import TERMINAL_CODES, can_retry_request, retry_delay
from .document_lifecycle import (
    DEFAULT_WAIT_INTERVAL_MS,
    DEFAULT_WAIT_TIMEOUT_MS,
    DOCUMENT_STATUS_CONTRACT,
    AttemptState,
    DimensionState,
    DocumentIncompleteError,
    DocumentStatus,
    DocumentStatusError,
    DocumentStatusReadiness,
    DocumentSupersededError,
    DocumentWaitCancelledError,
    DocumentWaitTimeoutError,
    ReadinessDimension,
    ReadinessNotRequestedError,
    ReadinessUnknownError,
    ValidationError,
    run_wait_for_document_async,
    run_wait_for_document_sync,
    validate_document_status_payload,
    validate_wait_params,
)
from .memory import MemoryClient


class _RequiredSkillDistillProps(TypedDict):
    name: str
    description: str
    content: str


class SkillDistillProps(_RequiredSkillDistillProps, total=False):
    """Caller-authored content for a governed skill candidate."""

    license: str


ExhibitKind = Literal[
    "figure",
    "chart",
    "diagram",
    "image",
    "schematic",
    "slide",
    "table",
]


class ExhibitProps(TypedDict, total=False):
    """Multimodal still-image or structured tabular exhibit props (`NodeType::Exhibit`, `D-X8`).

    Binary image/PDF bytes never live in graph storage (`I6`); ``asset_key``,
    ``thumbnail_key``, ``sha256``, and ``source_withheld`` are server-owned custody fields.
    """

    exhibit_kind: ExhibitKind
    label_in_doc: Optional[str]
    caption: Optional[str]
    visual_summary: str
    ocr_text: Optional[str]
    asset_key: Optional[str]
    thumbnail_key: Optional[str]
    sha256: Optional[str]
    source_withheld: Optional[str]
    mime_type: Optional[str]
    dimensions_px: Optional[Tuple[int, int]]
    page: Optional[int]
    bbox_norm: Optional[Tuple[float, float, float, float]]
    structured_data: Any


AboutRole = Literal["subject", "object", "topic", "callout"]


class AboutProps(TypedDict, total=False):
    """Properties for ``ABOUT`` edges (``props._type = "About"``, `D-X3`/`D-X8`)."""

    role: Optional[AboutRole]


class DepictsProps(TypedDict, total=False):
    """Properties for ``DEPICTS`` multimodal depiction edges (``props._type = "Depicts"``, `D-X8`)."""

    role: Optional[str]


class ExhibitOfProps(TypedDict, total=False):
    """Properties for server-owned ``EXHIBIT_OF`` custody edges (``props._type = "ExhibitOf"``, `D-X8`)."""


class CausesProps(TypedDict, total=False):
    """Properties for ``CAUSES`` causal reasoning edges (``props._type = "Causes"``, `D-X4`)."""

    mechanism_uid: Optional[str]
    necessity: Optional[str]
    lag: Optional[str]
    confidence_basis: Optional[str]


NavigateMove = Literal[
    "search", "open", "around", "follow", "walk", "lookup", "context", "more", "check"
]


def _navigate_body(action: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    """The ``POST /navigate`` body: the move plus every argument that was given."""
    body: Dict[str, Any] = {"action": action}
    for key, value in fields.items():
        if value is None:
            continue
        body[key] = list(value) if key == "range" else value
    return body


def _merge_non_none(
    body: dict[str, Any],
    optional: dict[str, Any],
    extra: dict[str, Any] | None = None,
    *,
    protected_keys: tuple[str, ...] = (),
) -> dict[str, Any]:
    for key, value in optional.items():
        if value is not None:
            body[key] = value
    if extra:
        for key, value in extra.items():
            if value is not None and key not in protected_keys:
                body[key] = value
    return body


def _create_skill_body(
    *,
    name: str,
    description: str,
    content: str,
    skill_source: str,
    summary: str | None,
    space_uid: str | None,
    step_uses: list[str] | None,
    agent_id: str | None,
    extra: dict[str, Any],
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "action": "create",
        "name": name,
        "description": description,
        "content": content,
        "skill_source": skill_source,
    }
    return _merge_non_none(
        body,
        {
            "summary": summary,
            "space_uid": space_uid,
            "step_uses": step_uses,
            "agent_id": agent_id,
        },
        extra,
        protected_keys=("action",),
    )


def _update_skill_body(
    uid: str,
    *,
    description: str | None,
    content: str | None,
    summary: str | None,
    step_uses: list[str] | None,
    expected_content_hash: str | None,
    agent_id: str | None,
    extra: dict[str, Any],
) -> dict[str, Any]:
    body: dict[str, Any] = {"action": "update", "uid": uid}
    return _merge_non_none(
        body,
        {
            "description": description,
            "content": content,
            "summary": summary,
            "step_uses": step_uses,
            "expected_content_hash": expected_content_hash,
            "agent_id": agent_id,
        },
        extra,
        protected_keys=("action", "uid"),
    )


def _set_skill_status_body(
    uid: str,
    *,
    status: str,
    expected_content_hash: str | None,
    status_reason: str | None,
    agent_id: str | None,
    extra: dict[str, Any],
) -> dict[str, Any]:
    body: dict[str, Any] = {"action": "set_status", "uid": uid, "status": status}
    return _merge_non_none(
        body,
        {
            "expected_content_hash": expected_content_hash,
            "status_reason": status_reason,
            "agent_id": agent_id,
        },
        extra,
        protected_keys=("action", "uid", "status"),
    )


def _get_skill_body(
    *,
    uid: str | None,
    name: str | None,
    space_uid: str | None,
) -> dict[str, Any]:
    if not uid and not name:
        raise ValueError("get_skill() requires at least one of uid or name")
    body: dict[str, Any] = {"action": "get"}
    return _merge_non_none(
        body,
        {"uid": uid, "name": name, "space_uid": space_uid},
    )


def _list_skills_body(
    *,
    status: str | None,
    granted_to: str | None,
    limit: int | None,
    offset: int | None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"action": "list"}
    return _merge_non_none(
        body,
        {
            "status": status,
            "granted_to": granted_to,
            "limit": limit,
            "offset": offset,
        },
    )


def _ontology_snapshot_body(
    schema_id: str,
    *,
    project_uid: str | None,
    object_types: list[str] | None,
    since_revision: int | None,
    expected_tombstone_generation: int | None,
    fail_closed_on_tombstone: bool,
    recorded_us_lte: int | None,
    include_relations: bool,
    clearance_tier: str | None,
    limit: int | None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "schema_id": schema_id,
        "fail_closed_on_tombstone": fail_closed_on_tombstone,
        "include_relations": include_relations,
    }
    return _merge_non_none(
        body,
        {
            "project_uid": project_uid,
            "object_types": object_types,
            "since_revision": since_revision,
            "expected_tombstone_generation": expected_tombstone_generation,
            "recorded_us_lte": recorded_us_lte,
            "clearance_tier": clearance_tier,
            "limit": limit,
        },
    )


def _create_domain_objects_batch_body(
    *,
    schema_id: str,
    objects: list[dict[str, Any]],
    project_uid: str | None,
    reason: str | None,
) -> dict[str, Any]:
    if not objects:
        raise ValueError("create_domain_objects_batch() requires a non-empty objects list")
    body: dict[str, Any] = {"schema_id": schema_id, "objects": objects}
    return _merge_non_none(body, {"project_uid": project_uid, "reason": reason})


def _create_domain_relation_body(
    *,
    schema_id: str,
    relation_type: str,
    from_uid: str,
    to_uid: str,
    fields: dict[str, Any] | None,
    confidence: float | None,
    project_uid: str | None,
    extra: dict[str, Any],
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "schema_id": schema_id,
        "relation_type": relation_type,
        "from_uid": from_uid,
        "to_uid": to_uid,
    }
    return _merge_non_none(
        body,
        {
            "fields": fields,
            "confidence": confidence,
            "project_uid": project_uid,
        },
        extra,
        protected_keys=("schema_id", "relation_type", "from_uid", "to_uid"),
    )


class MindGraph:
    """Client for the MindGraph REST API."""

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None = None,
        jwt: str | None = None,
        org_id: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 3,
        retry_backoff: float = 1.0,
    ):
        self.base_url = base_url.rstrip("/")
        self._max_retries = max_retries
        self._retry_backoff = retry_backoff
        if isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 0:
            raise ValueError("max_retries must be a non-negative integer")
        if not math.isfinite(retry_backoff) or retry_backoff < 0:
            raise ValueError("retry_backoff must be finite and non-negative")
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        elif jwt:
            headers["Authorization"] = f"Bearer {jwt}"
        if org_id:
            headers["X-MindGraph-Org"] = org_id
        self._client = httpx.Client(
            base_url=self.base_url, headers=headers, timeout=timeout
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> MindGraph:
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    # ---- HTTP helpers ----

    def _request(self, method: str, path: str, json: Any = None) -> Any:
        # Keep a keyed request stable even if its caller mutates the input while
        # we wait. The same payload and key must be sent on every attempt.
        json = deepcopy(json)
        retry_safe = can_retry_request(method, path, json)
        last_error: MindGraphError | None = None
        for attempt in range(self._max_retries + 1):
            resp = self._client.request(method, path, json=json)
            if resp.status_code >= 400:
                try:
                    body = resp.json()
                except Exception:
                    body = resp.text
                if (path.startswith("/memory/v1/") and resp.status_code not in (401, 403)
                        and resp.headers.get("x-mindgraph-contract") != "memory.v1"
                        and (resp.status_code in (404, 405) or isinstance(body, str))):
                    body = {"code": "endpoint_unavailable", "retriable": False}
                err = MindGraphError(
                    f"{method} {path} failed: {resp.status_code}",
                    resp.status_code,
                    body,
                )
                # A server hint never makes an unprotected write idempotent.
                if (resp.status_code == 503 and retry_safe and err.retriable is not False
                        and err.code not in TERMINAL_CODES and attempt < self._max_retries):
                    last_error = err
                    delay = retry_delay(resp.headers.get("retry-after"), self._retry_backoff, attempt)
                    time.sleep(delay)
                    continue
                raise err
            if path == "/v1/graph-clear":
                return clear_response(resp, 200)
            if path == "/clear" and isinstance(json, dict) and json.get("background"):
                return clear_response(resp, 202)
            if (path == "/memory/v1" or path.startswith("/memory/v1/")) and not 200 <= resp.status_code < 300:
                raise MindGraphError("Memory endpoint did not return success", resp.status_code,
                                     {"code": "endpoint_unavailable", "retriable": False})
            if path.startswith("/memory/v1/"):
                try:
                    value = resp.json()
                except Exception as exc:
                    raise MindGraphError("Incompatible memory response", resp.status_code,
                                         {"code": "incompatible_response"}) from exc
                valid = (isinstance(value, dict) and value.get("contract") == "memory.v1"
                         and resp.headers.get("x-mindgraph-contract") == "memory.v1"
                         and value.get("scope") == json["scope"]
                         and value.get("project_uid") == json.get("project_uid"))
                if path.endswith(("/context", "/profile")):
                    valid = valid and value.get("include_org_space") == json.get("include_org_space", False)
                if not valid:
                    raise MindGraphError("Incompatible memory response", resp.status_code,
                                         {"code": "incompatible_response"})
                return value
            if not resp.content:
                return None
            return resp.json()
        raise last_error  # type: ignore[misc]

    def memory(self, *, space_uid: str) -> MemoryClient:
        """Bind an immutable Space selector without making a request."""
        return MemoryClient(self, space_uid)

    def contracts(self) -> dict[str, list[str]]:
        """Read fully implemented/enabled contracts; never infer from a proxy error."""
        try:
            value = self._request("GET", "/memory/v1")
        except MindGraphError as error:
            if error.status in (401, 403):
                raise
            raise MindGraphError("Capability endpoint unavailable", error.status,
                                 {"code": "endpoint_unavailable"}) from error
        except Exception as error:
            raise MindGraphError("Capability endpoint unavailable", 0,
                                 {"code": "endpoint_unavailable"}) from error
        if (not isinstance(value, dict) or not isinstance(value.get("contracts"), list)
                or not all(isinstance(c, str) for c in value["contracts"])):
            raise MindGraphError("Invalid capability response", 200,
                                 {"code": "endpoint_unavailable"})
        return value

    # ---- Health ----

    def health(self) -> dict[str, str]:
        return self._request("GET", "/health")

    def stats(self) -> dict[str, Any]:
        return self._request("GET", "/stats")

    def schema_fill_stats(
        self, *, sample: int | None = None, layer: str | None = None
    ) -> Any:
        """Schema fill-rate report (measure-first tiering): per live node
        type, exact live count + sampled per-field fill rates; fields under
        5% flagged near-empty. ``sample`` caps per-type sampling (default
        1000); ``layer`` restricts (e.g. "epistemic")."""
        qs = "&".join(
            f"{k}={v}"
            for k, v in (("sample", sample), ("layer", layer))
            if v is not None
        )
        return self._request("GET", f"/stats/schema-fill{'?' + qs if qs else ''}")

    # ---- Reality Layer ----

    def capture(self, **kwargs: Any) -> Any:
        return self._request("POST", "/reality/capture", kwargs)

    def entity(self, **kwargs: Any) -> Any:
        return self._request("POST", "/reality/entity", kwargs)

    def series(self, **kwargs: Any) -> Any:
        """Call the action-dispatch time-series endpoint directly."""
        return self._request("POST", "/reality/series", kwargs)

    def create_series(
        self,
        entity_uid: str,
        name: str,
        temporality: str,
        *,
        description: str | None = None,
        unit: str | None = None,
        period_unit: str | None = None,
        fiscal_year_end: dict[str, int] | None = None,
        value_kind: str | None = None,
        default_source_uid: str | None = None,
        origin: str | None = None,
        space_uid: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "action": "create",
            "entity_uid": entity_uid,
            "name": name,
            "temporality": temporality,
        }
        optional = {
            "description": description,
            "unit": unit,
            "period_unit": period_unit,
            "fiscal_year_end": fiscal_year_end,
            "value_kind": value_kind,
            "default_source_uid": default_source_uid,
            "origin": origin,
            "space_uid": space_uid,
            "agent_id": agent_id,
        }
        body.update(
            {key: value for key, value in optional.items() if value is not None}
        )
        return self._request("POST", "/reality/series", body)

    def append_series(
        self,
        series_uid: str,
        points: list[dict[str, Any]],
        *,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "action": "append",
            "series_uid": series_uid,
            "points": points,
        }
        if agent_id is not None:
            body["agent_id"] = agent_id
        return self._request("POST", "/reality/series", body)

    def series_window(
        self,
        series_uid: str,
        from_: int,
        to: int,
        *,
        cursor: int | None = None,
        limit: int | None = None,
        project_uid: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "action": "window",
            "series_uid": series_uid,
            "from": from_,
            "to": to,
        }
        if cursor is not None:
            body["cursor"] = cursor
        if limit is not None:
            body["limit"] = limit
        if project_uid is not None:
            body["project_uid"] = project_uid
        return self._request("POST", "/reality/series", body)

    def aggregate_series(
        self,
        series_uid: str,
        from_: int,
        to: int,
        bucket: str,
        agg: str,
        *,
        fill: str | None = None,
        project_uid: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "action": "aggregate",
            "series_uid": series_uid,
            "from": from_,
            "to": to,
            "bucket": bucket,
            "agg": agg,
        }
        if fill is not None:
            body["fill"] = fill
        if project_uid is not None:
            body["project_uid"] = project_uid
        return self._request("POST", "/reality/series", body)

    def latest_series(
        self, series_uid: str, *, project_uid: str | None = None
    ) -> dict[str, Any]:
        body = {"action": "latest", "series_uid": series_uid}
        if project_uid is not None:
            body["project_uid"] = project_uid
        return self._request(
            "POST",
            "/reality/series",
            body,
        )

    def list_series_for_entity(
        self, entity_uid: str, *, project_uid: str | None = None
    ) -> dict[str, Any]:
        body = {"action": "list_for_entity", "entity_uid": entity_uid}
        if project_uid is not None:
            body["project_uid"] = project_uid
        return self._request(
            "POST",
            "/reality/series",
            body,
        )

    def batch_latest_series(
        self,
        entity_uids: list[str],
        *,
        series_names: list[str] | None = None,
        project_uid: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "action": "batch_latest",
            "entity_uids": entity_uids,
        }
        if series_names is not None:
            body["series_names"] = series_names
        if project_uid is not None:
            body["project_uid"] = project_uid
        return self._request("POST", "/reality/series", body)

    def batch_aggregate_series(
        self,
        series_uids: list[str],
        from_: int,
        to: int,
        bucket: str,
        agg: str,
        *,
        fill: str | None = None,
        project_uid: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "action": "batch_aggregate",
            "series_uids": series_uids,
            "from": from_,
            "to": to,
            "bucket": bucket,
            "agg": agg,
        }
        if fill is not None:
            body["fill"] = fill
        if project_uid is not None:
            body["project_uid"] = project_uid
        return self._request("POST", "/reality/series", body)

    def delete_series(
        self,
        series_uid: str,
        *,
        reason: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "action": "delete_series",
            "series_uid": series_uid,
        }
        if reason is not None:
            body["reason"] = reason
        if agent_id is not None:
            body["agent_id"] = agent_id
        return self._request("POST", "/reality/series", body)

    def find_or_create_entity(
        self,
        label: str,
        props: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "action": "create",
            "label": label,
            "props": {"entity_type": "other", **(props or {})},
        }
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/reality/entity", body)

    def find_or_create_person(
        self,
        label: str,
        props: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or find a Person entity. Sets ``entity_type`` to ``"person"``."""
        merged = {"entity_type": "person", **(props or {})}
        return self.find_or_create_entity(label, merged, agent_id)

    def find_or_create_organization(
        self,
        label: str,
        props: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or find an Organization entity. Sets ``entity_type`` to ``"organization"``."""
        merged = {"entity_type": "organization", **(props or {})}
        return self.find_or_create_entity(label, merged, agent_id)

    def find_or_create_nation(
        self,
        label: str,
        props: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or find a Nation entity. Sets ``entity_type`` to ``"nation"``."""
        merged = {"entity_type": "nation", **(props or {})}
        return self.find_or_create_entity(label, merged, agent_id)

    def find_or_create_event(
        self,
        label: str,
        props: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or find an Event entity. Sets ``entity_type`` to ``"event"``."""
        merged = {"entity_type": "event", **(props or {})}
        return self.find_or_create_entity(label, merged, agent_id)

    def find_or_create_place(
        self,
        label: str,
        props: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or find a Place entity. Sets ``entity_type`` to ``"place"``."""
        merged = {"entity_type": "place", **(props or {})}
        return self.find_or_create_entity(label, merged, agent_id)

    def find_or_create_concept(
        self,
        label: str,
        props: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or find a Concept entity. Sets ``entity_type`` to ``"concept"``."""
        merged = {"entity_type": "concept", **(props or {})}
        return self.find_or_create_entity(label, merged, agent_id)

    def add_observation(
        self,
        label: str,
        description: str,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Capture an observation via the Reality layer.

        Posts to ``/reality/capture`` with action ``observation``.
        """
        body: dict[str, Any] = {
            "action": "observation",
            "label": label,
            "summary": description,
        }
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/reality/capture", body)

    def resolve_entity(
        self,
        text: str,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Resolve *text* to an existing entity via alias matching.

        Returns ``{"uid": "<uid>"}`` or ``{"uid": null}`` if no match.
        """
        body: dict[str, Any] = {"action": "resolve", "text": text}
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/reality/entity", body)

    def fuzzy_resolve_entity(
        self,
        text: str,
        limit: int = 5,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Fuzzy-match *text* against existing entities.

        Returns ``{"matches": [{"uid", "label", "score"}, ...]}``.
        """
        body: dict[str, Any] = {"action": "fuzzy_resolve", "text": text, "limit": limit}
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/reality/entity", body)

    # ---- Epistemic Layer ----

    def argue(self, **kwargs: Any) -> Any:
        return self._request("POST", "/epistemic/argument", kwargs)

    def inquire(self, **kwargs: Any) -> Any:
        return self._request("POST", "/epistemic/inquiry", kwargs)

    def structure(self, **kwargs: Any) -> Any:
        return self._request("POST", "/epistemic/structure", kwargs)

    def add_claim(
        self,
        label: str,
        content: str,
        confidence: float | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Add a claim (hypothesis) via the Epistemic layer.

        Posts to ``/epistemic/inquiry`` with action ``hypothesis``.
        """
        body: dict[str, Any] = {
            "action": "hypothesis",
            "label": label,
            "summary": content,
        }
        if confidence is not None:
            body["confidence"] = confidence
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/epistemic/inquiry", body)

    def add_evidence(
        self,
        label: str,
        description: str,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Add evidence via the Epistemic argument endpoint.

        Posts to ``/epistemic/argument`` with an evidence object.
        """
        body: dict[str, Any] = {
            "evidence": {
                "label": label,
                "summary": description,
            },
        }
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/epistemic/argument", body)

    # ---- Intent Layer ----

    def commit(self, **kwargs: Any) -> Any:
        return self._request("POST", "/intent/commitment", kwargs)

    def deliberate(self, **kwargs: Any) -> Any:
        return self._request("POST", "/intent/deliberation", kwargs)

    def open_decision(
        self,
        label: str,
        *,
        summary: str | None = None,
        props: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Open a new decision for deliberation. Returns the Decision node."""
        body: dict[str, Any] = {"action": "open_decision", "label": label}
        if summary:
            body["summary"] = summary
        if props:
            body["props"] = props
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/intent/deliberation", body)

    def add_option(
        self,
        decision_uid: str,
        label: str,
        *,
        summary: str | None = None,
        props: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Add an option to an open decision. Returns the Option node."""
        body: dict[str, Any] = {
            "action": "add_option",
            "decision_uid": decision_uid,
            "label": label,
        }
        if summary:
            body["summary"] = summary
        if props:
            body["props"] = props
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/intent/deliberation", body)

    def resolve_decision(
        self,
        decision_uid: str,
        chosen_option_uid: str,
        *,
        summary: str | None = None,
        props: dict[str, Any] | None = None,
        informs_uid: list[str] | None = None,
        as_of_date: str | None = None,
        session_id: str | None = None,
        retrieval_trace_id: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Resolve a decision by choosing an option.

        *chosen_option_uid* must be the uid of an option previously added
        via :meth:`add_option`.
        """
        body: dict[str, Any] = {
            "action": "resolve",
            "decision_uid": decision_uid,
            "chosen_option_uid": chosen_option_uid,
        }
        if summary:
            body["summary"] = summary
        if props:
            body["props"] = props
        if informs_uid:
            body["informs_uid"] = informs_uid
        if as_of_date:
            body["as_of_date"] = as_of_date
        if session_id:
            body["session_id"] = session_id
        if retrieval_trace_id:
            body["retrieval_trace_id"] = retrieval_trace_id
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/intent/deliberation", body)

    # ---- Action Layer ----

    def procedure(self, **kwargs: Any) -> Any:
        return self._request("POST", "/action/procedure", kwargs)

    def risk(self, **kwargs: Any) -> Any:
        return self._request("POST", "/action/risk", kwargs)

    def create_skill(
        self,
        *,
        name: str,
        description: str,
        content: str,
        skill_source: str = "authored",
        summary: str | None = None,
        space_uid: str | None = None,
        step_uses: list[str] | None = None,
        agent_id: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Create a governed skill candidate via ``POST /action/skill``."""
        body = _create_skill_body(
            name=name,
            description=description,
            content=content,
            skill_source=skill_source,
            summary=summary,
            space_uid=space_uid,
            step_uses=step_uses,
            agent_id=agent_id,
            extra=kwargs,
        )
        return self._request("POST", "/action/skill", body)

    def update_skill(
        self,
        uid: str,
        *,
        description: str | None = None,
        content: str | None = None,
        summary: str | None = None,
        step_uses: list[str] | None = None,
        expected_content_hash: str | None = None,
        agent_id: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Update a governed skill candidate via ``POST /action/skill``."""
        body = _update_skill_body(
            uid,
            description=description,
            content=content,
            summary=summary,
            step_uses=step_uses,
            expected_content_hash=expected_content_hash,
            agent_id=agent_id,
            extra=kwargs,
        )
        return self._request("POST", "/action/skill", body)

    def set_skill_status(
        self,
        uid: str,
        *,
        status: str,
        expected_content_hash: str | None = None,
        status_reason: str | None = None,
        agent_id: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Transition a governed skill's review status via ``POST /action/skill``."""
        body = _set_skill_status_body(
            uid,
            status=status,
            expected_content_hash=expected_content_hash,
            status_reason=status_reason,
            agent_id=agent_id,
            extra=kwargs,
        )
        return self._request("POST", "/action/skill", body)

    def get_skill(
        self,
        *,
        uid: str | None = None,
        name: str | None = None,
        space_uid: str | None = None,
    ) -> dict[str, Any]:
        """Fetch a governed skill by ``uid`` or ``name`` via ``POST /action/skill``."""
        body = _get_skill_body(uid=uid, name=name, space_uid=space_uid)
        return self._request("POST", "/action/skill", body)

    def list_skills(
        self,
        *,
        status: str | None = None,
        granted_to: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> dict[str, Any]:
        """List governed skills via ``POST /action/skill``."""
        body = _list_skills_body(
            status=status,
            granted_to=granted_to,
            limit=limit,
            offset=offset,
        )
        return self._request("POST", "/action/skill", body)

    # ---- Memory Layer ----

    def session(self, **kwargs: Any) -> Any:
        return self._request("POST", "/memory/session", kwargs)

    def journal(
        self,
        label: str,
        props: dict[str, Any] | None = None,
        *,
        summary: str | None = None,
        session_uid: str | None = None,
        relevant_node_uids: list[str] | None = None,
        confidence: float | None = None,
        salience: float | None = None,
        agent_id: str | None = None,
    ) -> Any:
        body: dict[str, Any] = {"action": "journal", "label": label}
        if props:
            body["props"] = props
        if summary:
            body["summary"] = summary
        if session_uid:
            body["session_uid"] = session_uid
        if relevant_node_uids:
            body["relevant_node_uids"] = relevant_node_uids
        if confidence is not None:
            body["confidence"] = confidence
        if salience is not None:
            body["salience"] = salience
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/memory/session", body)

    @overload
    def distill(
        self,
        *,
        label: str,
        output_type: Literal["skill"],
        props: SkillDistillProps,
        summary: str | None = None,
        confidence: float | None = None,
        salience: float | None = None,
        summarizes_uids: list[str] | None = None,
        session_uid: str | None = None,
        work_uid: str | None = None,
        execution_uid: str | None = None,
        idempotency_key: str | None = None,
        supersedes_uid: str | None = None,
        agent_id: str | None = None,
    ) -> Any: ...

    @overload
    def distill(
        self,
        *,
        label: str,
        output_type: Literal["summary", "lesson"] = "summary",
        summary: str | None = None,
        confidence: float | None = None,
        salience: float | None = None,
        summarizes_uids: list[str] | None = None,
        session_uid: str | None = None,
        work_uid: str | None = None,
        execution_uid: str | None = None,
        idempotency_key: str | None = None,
        supersedes_uid: str | None = None,
        props: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> Any: ...

    def distill(self, **kwargs: Any) -> Any:
        return self._request("POST", "/memory/distill", kwargs)

    def memory_config(self, **kwargs: Any) -> Any:
        return self._request("POST", "/memory/config", kwargs)

    def memory_sync(self, **kwargs: Any) -> Any:
        return self._request("POST", "/memory/sync", kwargs)

    # ---- Memory (fast path) ----

    def remember(
        self,
        text: str,
        *,
        custom_id: str | None = None,
        label: str | None = None,
        props: dict[str, Any] | None = None,
        confidence: float | None = None,
        salience: float | None = None,
        agent_id: str | None = None,
        space_uid: str | None = None,
        on_near_duplicate: Literal["reuse", "create"] | None = None,
        async_embed: bool | None = None,
    ) -> dict[str, Any]:
        """Store a small piece of text as a memory.

        The node is searchable by text when this returns. On MindGraph Cloud
        the call returns before the vector is stored, so search by meaning
        follows shortly after (``searchable["vector_pending"]``); pass
        ``async_embed=False`` to wait for the vector. ``custom_id`` makes
        re-sends an upsert of the same node: new text bumps the version and
        keeps history; identical text is a no-op (``action == "unchanged"``).
        Without ``custom_id`` an exact duplicate is reused unless
        ``on_near_duplicate="create"``. ``bands_evaluated`` lists the
        duplicate checks that ran: a write that returns early skips
        ``semantic``, so its ``near_duplicates`` is empty.
        """
        body: dict[str, Any] = {"text": text}
        for key, value in (
            ("custom_id", custom_id),
            ("label", label),
            ("props", props),
            ("confidence", confidence),
            ("salience", salience),
            ("agent_id", agent_id),
            ("space_uid", space_uid),
            ("on_near_duplicate", on_near_duplicate),
            ("async_embed", async_embed),
        ):
            if value is not None:
                body[key] = value
        return self._request("POST", "/memory/remember", body)

    def forget(
        self,
        *,
        uid: str | None = None,
        custom_id: str | None = None,
        dry_run: bool = False,
        cascade: bool | None = None,
        reason: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Reversibly remove a memory by ``uid`` or ``custom_id``.

        Tombstones the node and (by default) its connected edges;
        ``dry_run=True`` previews the affected ``edge_uids`` without changing
        anything. Undo with ``restore(uid)`` and
        ``evolve(action="restore_edge", uid=edge_uid)`` per edge.

        The response carries ``aliases_kept``: how many other memories the caller
        can see still hold the forgotten label as an alias (at most 100); servers
        before mindgraph-rs #371 omit it. Refusals, as ``MindGraphError.code``:
        ``already_forgotten`` (404) when the memory is already forgotten, and
        ``merged`` (409) when it was merged into another memory (forget that one).
        """
        if not uid and not custom_id:
            raise ValueError("forget() requires uid or custom_id")
        body: dict[str, Any] = {}
        if uid:
            body["uid"] = uid
        else:
            body["custom_id"] = custom_id
        if dry_run:
            body["dry_run"] = True
        if cascade is not None:
            body["cascade"] = cascade
        if reason:
            body["reason"] = reason
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/memory/forget", body)

    def set_remember_instructions(
        self,
        text: str,
        *,
        space_uid: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Operator guidance for what agents should remember into a Space.

        Surfaced on every ``remember()`` response and on
        ``retrieve_context()``. An empty string clears it.
        """
        body: dict[str, Any] = {"action": "set_remember_instructions", "text": text}
        if space_uid:
            body["space_uid"] = space_uid
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/memory/config", body)

    def get_remember_instructions(self, *, space_uid: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"action": "get_remember_instructions"}
        if space_uid:
            body["space_uid"] = space_uid
        return self._request("POST", "/memory/config", body)

    # ---- Agent Layer ----

    def plan(self, **kwargs: Any) -> Any:
        return self._request("POST", "/agent/plan", kwargs)

    def governance(self, **kwargs: Any) -> Any:
        return self._request("POST", "/agent/governance", kwargs)

    def execution(self, **kwargs: Any) -> Any:
        return self._request("POST", "/agent/execution", kwargs)

    # ---- Cross-cutting ----

    def merge_candidates(self) -> list[dict[str, Any]]:
        """Pending merge candidates: suspected duplicate pairs recorded by the
        dedup pipeline's ambiguous zone, awaiting merge/dismiss (server >= 1.3).
        """
        return self._request("POST", "/retrieve", {"action": "merge_candidates"})

    def stale_derivations(
        self, limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        """Derived statements awaiting repair after a load-bearing premise changed."""
        return self._request(
            "POST",
            "/retrieve",
            {"action": "stale_derivations", "limit": limit, "offset": offset},
        )

    @overload
    def retrieve(self, *, action: Literal["forage", "curation_counts"], **kwargs: Any) -> dict[str, Any]: ...

    @overload
    def retrieve(
        self, *, action: Literal[
            "text", "semantic", "hybrid", "active_goals", "open_questions", "weak_claims",
            "pending_approvals", "unresolved_contradictions", "merge_candidates",
            "stale_derivations", "preferences", "layer", "recent",
        ], **kwargs: Any,
    ) -> list[dict[str, Any]]: ...

    @overload
    def retrieve(self, **kwargs: Any) -> Union[list[dict[str, Any]], dict[str, Any]]: ...

    def retrieve(self, **kwargs: Any) -> Union[list[dict[str, Any]], dict[str, Any]]:
        """Retrieve by action. Forage and curation counts return objects.
        Other actions return lists. Semantic retrieval needs an embedding provider.
        """
        return self._request("POST", "/retrieve", kwargs)

    def preferences(
        self,
        query: str | None = None,
        k: int = 10,
        limit: int | None = None,
        offset: int | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve the user's preferences (stated or learned).

        With *query*, returns topic-relevant preferences — the semantic leg
        bridges low lexical overlap, so ``"suggest a hotel"`` surfaces a
        stored ``"loved the rooftop pool"``. Without *query*, returns all
        preferences, most salient first. Either way the result is a list of
        search results (``{"node": ..., "score": ...}``); ``score`` is
        relevance with a query, salience without. Use this for
        advice/recommendation requests so answers reflect what the user likes.
        """
        body: dict[str, Any] = {"action": "preferences"}
        if query is not None:
            body["query"] = query
            body["k"] = k
        if limit is not None:
            body["limit"] = limit
        if offset is not None:
            body["offset"] = offset
        return self._request("POST", "/retrieve", body)

    def traverse(self, **kwargs: Any) -> Any:
        """POST /traverse. Steps in the response carry ``path_cost`` (sum of
        -ln(edge weight) along the selected cheapest path; lower = stronger) and
        ``path_confidence`` (product of edge confidences; a ranking signal,
        not a calibrated probability). ``depth`` is the hop count of that
        min-cost witness path, which may exceed the fewest-hop distance."""
        return self._request("POST", "/traverse", kwargs)

    def evolve(self, **kwargs: Any) -> Any:
        return self._request("POST", "/evolve", kwargs)

    # ---- Node CRUD ----

    def get_node(self, uid: str) -> dict[str, Any]:
        return self._request("GET", f"/node/{uid}")

    def add_node(
        self,
        label: str,
        node_type: str | None = None,
        props: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a node via the low-level CRUD endpoint.

        The server requires ``props["_type"]`` to determine the node variant.
        If *node_type* is provided and ``_type`` is not already in *props*,
        it is injected automatically.
        """
        body: dict[str, Any] = {"label": label}
        p = dict(props or {})
        if node_type and "_type" not in p:
            p["_type"] = node_type
        body["props"] = p
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/node", body)

    def update_node(self, uid: str, **kwargs: Any) -> dict[str, Any]:
        return self._request("PATCH", f"/node/{uid}", kwargs)

    def delete_node(self, uid: str) -> None:
        self._request("DELETE", f"/node/{uid}")

    def batch_delete_nodes(
        self,
        uids: list[str] | None = None,
        agent_id: str | None = None,
        filter: dict[str, Any] | None = None,
        reason: str | None = None,
        by: str | None = None,
        hard_purge: bool = False,
    ) -> dict[str, Any]:
        """Batch tombstone-cascade nodes by UIDs, agent_id, and/or filter.

        Returns counts of nodes/edges tombstoned and purged.
        """
        body: dict[str, Any] = {"hard_purge": hard_purge}
        if uids:
            body["uids"] = uids
        if agent_id:
            body["agent_id"] = agent_id
        if filter:
            body["filter"] = filter
        if reason:
            body["reason"] = reason
        if by:
            body["by"] = by
        return self._request("POST", "/nodes/delete", body)

    def get_node_history(self, uid: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/node/{uid}/history")

    def get_node_at_version(self, uid: str, version: int) -> dict[str, Any]:
        return self._request("GET", f"/node/{uid}/history/{version}")

    # ---- Edge CRUD ----

    def add_link(
        self,
        from_uid: str,
        to_uid: str,
        edge_type: str,
        agent_id: str | None = None,
    ) -> Any:
        body: dict[str, Any] = {
            "from_uid": from_uid,
            "to_uid": to_uid,
            "edge_type": edge_type,
        }
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/link", body)

    def add_edge(
        self,
        from_uid: str,
        to_uid: str,
        edge_type: str,
        *,
        weight: float | None = None,
        props: dict[str, Any] | None = None,
        agent_id: str | None = None,
    ) -> Any:
        """Create an edge via the low-level CRUD endpoint.

        The server requires ``props["_type"]`` to determine the edge variant.
        If *edge_type* is provided and ``_type`` is not already in *props*,
        it is injected automatically.
        """
        body: dict[str, Any] = {
            "from_uid": from_uid,
            "to_uid": to_uid,
        }
        p = dict(props or {})
        if edge_type and "_type" not in p:
            p["_type"] = edge_type
        body["props"] = p
        if weight is not None:
            body["weight"] = weight
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/edge", body)

    def update_edge(self, uid: str, **kwargs: Any) -> Any:
        return self._request("PATCH", f"/edge/{uid}", kwargs)

    def delete_edge(self, uid: str) -> None:
        self._request("DELETE", f"/edge/{uid}")

    def get_edge_history(self, uid: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/edge/{uid}/history")

    def get_edges(
        self,
        from_uid: str | None = None,
        to_uid: str | None = None,
    ) -> list[dict[str, Any]]:
        """List edges filtered by source and/or target node.

        At least one of *from_uid* or *to_uid* is **required** — the server
        returns 400 if neither is provided.
        """
        if not from_uid and not to_uid:
            raise ValueError("at least one of from_uid or to_uid is required")
        params: dict[str, str] = {}
        if from_uid:
            params["from_uid"] = from_uid
        if to_uid:
            params["to_uid"] = to_uid
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        return self._request("GET", f"/edges?{qs}")

    def get_edge_between(
        self,
        from_uid: str,
        to_uid: str,
        edge_type: str | None = None,
    ) -> list[dict[str, Any]]:
        params = {"from_uid": from_uid, "to_uid": to_uid}
        if edge_type:
            params["edge_type"] = edge_type
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        return self._request("GET", f"/edge/between?{qs}")

    # ---- Search ----

    def search(
        self,
        query: str,
        node_type: str | None = None,
        layer: str | None = None,
        limit: int | None = None,
        min_score: float | None = None,
        include_edges: bool = False,
        include_chunks: bool = False,
        *,
        project_uid: str | None = None,
    ) -> list[dict[str, Any]] | dict[str, Any]:
        """Full-text search over nodes.

        When ``include_edges`` or ``include_chunks`` is True the response is an
        enriched dict with ``results``, ``edges``, and ``chunks`` keys.
        Otherwise a flat list of search results is returned.
        """
        body: dict[str, Any] = {"query": query}
        if project_uid:
            body["project_uid"] = project_uid
        if node_type:
            body["node_type"] = node_type
        if layer:
            body["layer"] = layer
        if limit:
            body["limit"] = limit
        if min_score is not None:
            body["min_score"] = min_score
        if include_edges:
            body["include_edges"] = True
        if include_chunks:
            body["include_chunks"] = True
        return self._request("POST", "/search", body)

    def hybrid_search(
        self,
        query: str,
        k: int | None = None,
        node_types: list[str] | None = None,
        layer: str | None = None,
        explain: bool = False,
        *,
        project_uid: str | None = None,
    ) -> list[dict[str, Any]]:
        """Hybrid BM25 + vector search with reciprocal rank fusion.

        With ``explain=True`` each result carries a ``legs`` list — the
        "why retrieved" detail: which legs (``fts``/``vec``) surfaced it,
        the 1-based within-leg rank the fusion used, and the leg's raw
        score. The fused ``score`` reconstructs as ``sum(1/(60 + rank))``.
        Requires server >= 1.2.0; older servers ignore the flag.
        """
        body: dict[str, Any] = {"action": "hybrid", "query": query}
        if project_uid:
            body["project_uid"] = project_uid
        if k:
            body["k"] = k
        if node_types:
            body["node_types"] = node_types
        if layer:
            body["layer"] = layer
        if explain:
            body["explain"] = True
        return self._request("POST", "/retrieve", body)

    # ---- Nodes listing ----

    def get_nodes(
        self,
        node_type: str | None = None,
        layer: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> Any:
        params: dict[str, str] = {}
        if node_type:
            params["node_type"] = node_type
        if layer:
            params["layer"] = layer
        if limit is not None:
            params["limit"] = str(limit)
        if offset is not None:
            params["offset"] = str(offset)
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        return self._request("GET", f"/nodes?{qs}")

    def get_agent_nodes(self, agent_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/agent/{agent_id}/nodes")

    # ---- Batch ----

    def batch(self, **kwargs: Any) -> Any:
        return self._request("POST", "/batch", kwargs)

    def get_nodes_batch(self, uids: list[str]) -> list[dict[str, Any]]:
        """Fetch multiple nodes by UID in a single request."""
        return self._request("POST", "/nodes/batch", {"uids": uids})

    def get_edges_batch(self, uids: list[str]) -> list[dict[str, Any]]:
        """Fetch all edges between a set of node UIDs."""
        return self._request("POST", "/edges/batch", {"uids": uids})

    # ---- Embeddings ----

    def configure_embeddings(self, **kwargs: Any) -> Any:
        return self._request("POST", "/embeddings/configure", kwargs)

    def embedding_search(self, **kwargs: Any) -> Any:
        return self._request("POST", "/embeddings/search", kwargs)

    def embedding_search_text(self, **kwargs: Any) -> Any:
        return self._request("POST", "/embeddings/search-text", kwargs)

    def get_embedding(self, uid: str) -> Any:
        return self._request("GET", f"/node/{uid}/embedding")

    def set_embedding(self, uid: str, vector: list[float]) -> None:
        self._request("PUT", f"/node/{uid}/embedding", {"vector": vector})

    def delete_embedding(self, uid: str) -> None:
        self._request("DELETE", f"/node/{uid}/embedding")

    # ---- Entity resolution ----

    def merge_entities(
        self,
        keep_uid: str,
        merge_uid: str,
        agent_id: str | None = None,
    ) -> Any:
        body: dict[str, Any] = {"keep_uid": keep_uid, "merge_uid": merge_uid}
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/entities/merge", body)

    def add_alias(
        self,
        text: str,
        canonical_uid: str,
        score: float | None = None,
    ) -> Any:
        body: dict[str, Any] = {"text": text, "canonical_uid": canonical_uid}
        if score is not None:
            body["score"] = score
        return self._request("POST", "/alias", body)

    def get_aliases(self, uid: str) -> Any:
        return self._request("GET", f"/aliases/{uid}")

    def resolve_alias(self, text: str) -> Any:
        from urllib.parse import quote

        return self._request("GET", f"/resolve?text={quote(text)}")

    # ---- Export / Import ----

    def export_graph(self) -> Any:
        return self._request("GET", "/export")

    def export_provenance(self, document_uid: str) -> Any:
        """One document's extraction provenance as JSON-LD (PROV-O + CiTO +
        W3C Web Annotation anchors). Positions are chunk-relative UTF-8 byte
        offsets (``mg:offsetUnit``)."""
        from urllib.parse import quote

        return self._request(
            "GET", f"/export/prov?document_uid={quote(document_uid, safe='')}"
        )

    def import_graph(self, data: Any) -> Any:
        return self._request("POST", "/import", data)

    # ---- Lifecycle ----

    def decay(
        self,
        half_life_secs: float,
        min_salience: float | None = None,
        min_age_secs: float | None = None,
    ) -> Any:
        body: dict[str, Any] = {"half_life_secs": half_life_secs}
        if min_salience is not None:
            body["min_salience"] = min_salience
        if min_age_secs is not None:
            body["min_age_secs"] = min_age_secs
        return self._request("POST", "/decay", body)

    def purge(self, before: float | None = None) -> Any:
        body: dict[str, Any] = {}
        if before is not None:
            body["before"] = before
        return self._request("POST", "/purge", body)

    # ---- Epistemic queries ----

    def get_goals(self) -> list[dict[str, Any]]:
        return self._request("GET", "/goals")

    def get_open_decisions(self) -> list[dict[str, Any]]:
        return self._request("GET", "/decisions")

    def get_open_questions(self) -> list[dict[str, Any]]:
        return self._request("GET", "/questions")

    def get_weak_claims(self) -> list[dict[str, Any]]:
        return self._request("GET", "/claims/weak")

    def get_contradictions(self) -> list[Any]:
        return self._request("GET", "/contradictions")

    def get_pending_approvals(self) -> list[dict[str, Any]]:
        return self._request("GET", "/approvals/pending")

    # ---- Traversal shortcuts ----

    def reasoning_chain(self, uid: str, max_depth: int = 5) -> list[dict[str, Any]]:
        r = self._request(
            "POST",
            "/traverse",
            {"action": "chain", "start_uid": uid, "max_depth": max_depth},
        )
        return r.get("steps", []) if isinstance(r, dict) else r

    def neighborhood(self, uid: str, max_depth: int = 1) -> list[dict[str, Any]]:
        r = self._request(
            "POST",
            "/traverse",
            {"action": "neighborhood", "start_uid": uid, "max_depth": max_depth},
        )
        return r.get("steps", []) if isinstance(r, dict) else r

    def epistemic_support(
        self,
        uid: str,
        *,
        k: int = 3,
        max_hops: int = 6,
    ) -> dict[str, Any]:
        """EA7 Use 2: weighted epistemic support chains & alternative-proof survival.

        Calls ``POST /traverse`` with ``action="epistemic_support"``. Returns
        ``survival_status`` (``supported`` / ``unbacked`` / ``partially_invalidated`` /
        ``unsupported_invalidated``), ``has_broken_dependency``, ``score_semantics``
        (``ranking_triage_not_bayesian_posterior``), and ranked ``chains``.
        """
        return self._request(
            "POST",
            "/traverse",
            {
                "action": "epistemic_support",
                "start_uid": uid,
                "k": k,
                "max_hops": max_hops,
            },
        )

    def forage(
        self,
        query: str,
        *,
        k: int | None = None,
        inhibit_invalidated: bool | None = None,
        inhibit_superseded: bool | None = None,
        max_bridge_degree: int | None = None,
        min_anchor_score: float | None = None,
        hnsw_max_dist: float | None = None,
        recorded_by: float | None = None,
        occurred_before: str | None = None,
    ) -> dict[str, Any]:
        """Cross-tree recursive-Datalog memory foraging (`POST /retrieve` `action="forage"`)."""
        body: dict[str, Any] = {"action": "forage", "query": query}
        if k is not None:
            body["k"] = k
        if inhibit_invalidated is not None:
            body["inhibit_invalidated"] = inhibit_invalidated
        if inhibit_superseded is not None:
            body["inhibit_superseded"] = inhibit_superseded
        if max_bridge_degree is not None:
            body["max_bridge_degree"] = max_bridge_degree
        if min_anchor_score is not None:
            body["min_anchor_score"] = min_anchor_score
        if hnsw_max_dist is not None:
            body["hnsw_max_dist"] = hnsw_max_dist
        if recorded_by is not None:
            body["recorded_by"] = recorded_by
        if occurred_before is not None:
            body["occurred_before"] = occurred_before
        return self._request("POST", "/retrieve", body)

    def pareto_paths(
        self,
        uid: str,
        *,
        end_uid: str | None = None,
        max_hops: int | None = None,
        reference_time: float | None = None,
    ) -> dict[str, Any]:
        """Multi-objective Pareto skyline reachability (`POST /traverse` `action="pareto_paths"`)."""
        body: dict[str, Any] = {"action": "pareto_paths", "start_uid": uid}
        if end_uid is not None:
            body["end_uid"] = end_uid
        if max_hops is not None:
            body["max_hops"] = max_hops
        if reference_time is not None:
            body["reference_time"] = reference_time
        return self._request("POST", "/traverse", body)

    def atms_support(
        self,
        uid: str,
        *,
        target_uids: list[str] | None = None,
        max_hops: int | None = None,
    ) -> dict[str, Any]:
        """Native ATMS minimal-environment truth maintenance (`POST /traverse` `action="atms_support"`)."""
        body: dict[str, Any] = {"action": "atms_support", "start_uid": uid}
        if target_uids is not None:
            body["target_uids"] = target_uids
        if max_hops is not None:
            body["max_hops"] = max_hops
        return self._request("POST", "/traverse", body)

    def detect_cycles(
        self,
        uid: str,
        *,
        target_uids: list[str] | None = None,
        edge_types: list[str] | None = None,
        max_hops: int | None = None,
    ) -> dict[str, Any]:
        """Native `<~ StronglyConnectedComponents` cycle detection (`POST /traverse` `action="cycles"`)."""
        body: dict[str, Any] = {"action": "cycles", "start_uid": uid}
        if target_uids is not None:
            body["target_uids"] = target_uids
        if edge_types is not None:
            body["edge_types"] = edge_types
        if max_hops is not None:
            body["max_hops"] = max_hops
        return self._request("POST", "/traverse", body)

    def thematic_highways(
        self,
        uid: str,
        *,
        k: int | None = None,
        max_distance: float | None = None,
    ) -> dict[str, Any]:
        """Upper-layer HNSW thematic highway neighbors (`POST /traverse` `action="thematic_highways"`)."""
        body: dict[str, Any] = {"action": "thematic_highways", "start_uid": uid}
        if k is not None:
            body["k"] = k
        if max_distance is not None:
            body["max_distance"] = max_distance
        return self._request("POST", "/traverse", body)

    def subgraph(
        self,
        uid: str,
        max_depth: int | None = None,
        direction: str | None = None,
        edge_types: list[str] | None = None,
        weight_threshold: float | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"start_uids": [uid]}
        if max_depth is not None:
            body["max_depth"] = max_depth
        if direction:
            body["direction"] = direction
        if edge_types:
            body["edge_types"] = edge_types
        if weight_threshold is not None:
            body["weight_threshold"] = weight_threshold
        return self._request("POST", "/subgraph", body)

    # ---- Lifecycle shortcuts ----

    def tombstone(
        self, uid: str, reason: str | None = None, agent_id: str | None = None
    ) -> Any:
        body: dict[str, Any] = {"action": "tombstone", "uid": uid}
        if reason:
            body["reason"] = reason
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/evolve", body)

    def restore(self, uid: str, agent_id: str | None = None) -> Any:
        body: dict[str, Any] = {"action": "restore", "uid": uid}
        if agent_id:
            body["agent_id"] = agent_id
        return self._request("POST", "/evolve", body)

    # ---- Ingestion & Retrieval ----

    def ingest_chunk(
        self,
        content: str,
        *,
        chunk_type: str | None = None,
        document_uid: str | None = None,
        chunk_index: int | None = None,
        label: str | None = None,
        layers: list[str] | None = None,
        agent_id: str | None = None,
        ontology_schema_id: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"content": content}
        if chunk_type:
            body["chunk_type"] = chunk_type
        if document_uid:
            body["document_uid"] = document_uid
        if chunk_index is not None:
            body["chunk_index"] = chunk_index
        if label:
            body["label"] = label
        if layers:
            body["layers"] = layers
        if agent_id:
            body["agent_id"] = agent_id
        if ontology_schema_id:
            body["ontology_schema_id"] = ontology_schema_id
        return self._request("POST", "/ingest/chunk", body)

    def ingest_document(
        self,
        content: str,
        *,
        title: str | None = None,
        project_uid: str | None = None,
        document_type: str | None = None,
        content_type: str | None = None,
        source_uri: str | None = None,
        chunk_size: int | None = None,
        chunk_overlap: float | None = None,
        layers: list[str] | None = None,
        agent_id: str | None = None,
        # Paper metadata
        authors: list[str] | None = None,
        abstract_text: str | None = None,
        doi: str | None = None,
        publication_date: str | None = None,
        journal: str | None = None,
        keywords: list[str] | None = None,
        citation_count: int | None = None,
        arxiv_id: str | None = None,
        language: str | None = None,
        page_offsets: list[dict[str, Any]] | None = None,
        page_count: int | None = None,
        mime_type: str | None = None,
        force_reingest: bool | None = None,
        ontology_schema_id: str | None = None,
        participants: list[dict[str, Any]] | None = None,
        occurred_at: str | None = None,
        context: str | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"content": content}
        if title:
            body["title"] = title
        if project_uid:
            body["project_uid"] = project_uid
        if document_type:
            body["document_type"] = document_type
        if content_type:
            body["content_type"] = content_type
        if source_uri:
            body["source_uri"] = source_uri
        if chunk_size is not None:
            body["chunk_size"] = chunk_size
        if chunk_overlap is not None:
            body["chunk_overlap"] = chunk_overlap
        if layers:
            body["layers"] = layers
        if agent_id:
            body["agent_id"] = agent_id
        if authors:
            body["authors"] = authors
        if abstract_text:
            body["abstract_text"] = abstract_text
        if doi:
            body["doi"] = doi
        if publication_date:
            body["publication_date"] = publication_date
        if journal:
            body["journal"] = journal
        if keywords:
            body["keywords"] = keywords
        if citation_count is not None:
            body["citation_count"] = citation_count
        if arxiv_id:
            body["arxiv_id"] = arxiv_id
        if language:
            body["language"] = language
        if page_offsets:
            # Each entry is {"page": int (1-based), "char_start": int}, where
            # char_start is a UTF-8 BYTE offset into `content` (not a codepoint
            # count) — use len(s.encode("utf-8")), or pages drift on non-ASCII text.
            body["page_offsets"] = page_offsets
        if page_count is not None:
            body["page_count"] = page_count
        if mime_type:
            body["mime_type"] = mime_type
        if force_reingest is not None:
            body["force_reingest"] = force_reingest
        if ontology_schema_id:
            body["ontology_schema_id"] = ontology_schema_id
        if participants:
            # Each entry is {"name": str, "organization": str|None, "role": str|None}.
            body["participants"] = participants
        if occurred_at:
            body["occurred_at"] = occurred_at
        if context:
            body["context"] = context
        return self._request("POST", "/ingest/document", body)

    def ingest_session(
        self,
        content: str,
        *,
        title: str | None = None,
        session_uid: str | None = None,
        chunk_size: int | None = None,
        chunk_overlap: float | None = None,
        layers: list[str] | None = None,
        agent_id: str | None = None,
        ontology_schema_id: str | None = None,
        participants: list[dict[str, Any]] | None = None,
        occurred_at: str | None = None,
        context: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Ingest a session transcript. Returns the job and the transcript Document.

        ``idempotency_key`` makes a retry safe: a request whose key already
        produced a transcript returns that Document with ``deduplicated: True``
        and an empty ``job_id`` instead of storing a second one. A server that
        predates the key ignores it and stores the transcript again. The client
        does not retry this call on its own, with or without a key.
        """
        body: dict[str, Any] = {"content": content}
        if title:
            body["title"] = title
        if session_uid:
            body["session_uid"] = session_uid
        if chunk_size is not None:
            body["chunk_size"] = chunk_size
        if chunk_overlap is not None:
            body["chunk_overlap"] = chunk_overlap
        if layers:
            body["layers"] = layers
        if agent_id:
            body["agent_id"] = agent_id
        if ontology_schema_id:
            body["ontology_schema_id"] = ontology_schema_id
        if participants:
            body["participants"] = participants
        if occurred_at:
            body["occurred_at"] = occurred_at
        if context:
            body["context"] = context
        if idempotency_key:
            body["idempotency_key"] = idempotency_key
        return self._request("POST", "/ingest/session", body)

    def retrieve_context(
        self,
        query: str,
        *,
        project_uid: str | None = None,
        node_limit: int | None = None,
        article_limit: int | None = None,
        chunk_limit: int | None = None,
        node_types: list[str] | None = None,
        layer: str | None = None,
        include_graph: bool | None = None,
        min_similarity: float | None = None,
        graph_expansion_limit: int | None = None,
        graph_max_depth: int | None = None,
        valid_at: str | None = None,
        as_of: str | None = None,
        occurred_from: str | None = None,
        occurred_to: str | None = None,
        format: str | None = None,
        max_tokens: int | None = None,
        sort: str | None = None,
        retrieval_mode: str | None = None,
        include_ledger: bool | None = None,
        article_char_limit: int | None = None,
        article_min_similarity: float | None = None,
        explain: bool | None = None,
        ontology: dict[str, Any] | None = None,
        intent: str | None = None,
        rerank: bool | None = None,
        known_on: str | None = None,
        include_forage: bool | None = None,
    ) -> dict[str, Any]:
        """Retrieve context from the knowledge graph.

        ``format="text"`` (server 1.14+) adds ``context_text``, ``used_tokens``,
        ``truncated`` and ``omitted`` — the canonical rendering every door
        shares (dated items, supersession and conflict markers, a hard token
        budget of ``max_tokens``, minimum 256, default 8000). ``sort`` orders
        ``graph.nodes`` (``"rank"`` default or ``"chronological"``);
        ``retrieval_mode="exhaustive"`` widens retrieval for list/count
        questions.

        Returns articles (synthesized wiki summaries), graph nodes with
        source_documents provenance, and optionally raw chunks.

        Each graph node may also carry an optional ``source_chunks`` array of
        citation-provenance spans. Each entry is a dict with keys:
        ``chunk_uid`` (str), ``char_start``/``char_end`` (int|None, UTF-8 byte
        offsets into the chunk), ``page_start``/``page_end`` (int|None, 1-based
        page numbers, None if no page map), ``quote`` (str|None, the verbatim
        source span when matched), and ``anchor`` (str|None, a JSON-encoded
        Web-Annotation selector string).

        Claim nodes may additionally carry an optional ``believed_by`` array of
        per-agent stances. Each entry is a dict with keys: ``agent_uid`` (str),
        ``agent_label`` (str), and ``confidence`` (float|None, the asserting
        agent's certainty, None if unspecified).

        Args:
            query: Natural language search query.
            project_uid: Corpus Project whose member sources define retrieval.
            node_limit: Max graph nodes (default 10).
            article_limit: Max wiki articles (default 3). Set 0 to skip.
            chunk_limit: Omit for the server default on text reads. Zero excludes
                source text and a positive limit requests source windows.
            node_types: Filter to specific node types.
            layer: Filter to a specific layer.
            include_graph: Include graph nodes and edges (default True).
            min_similarity: Minimum similarity threshold.
            graph_expansion_limit: Reserve up to this many node slots for
                cheapest-first graph expansion (default 0, direct-only).
            graph_max_depth: Maximum graph-expansion hops (default 2).
            valid_at: ISO-8601 date used to annotate temporal validity.
            as_of: Point-in-time perspective by **statement time**: a node
                is admitted when at least one of its source documents was
                stated (``occurred_at``, else ``publication_date``) on or
                before this ISO-8601 date; its own fact dates never exclude
                it. Nodes stated on both sides of the date keep only their
                earlier sources (``spans_as_of``); undated nodes stay; closed
                claims stay (annotated ``valid_at_time: False``). The
                response's ``time_filter.axis`` is ``statement_time``; use
                ``occurred_from``/``occurred_to`` for a fact-time window.
                Wiki articles are skipped under a time-scoped read. The
                response then carries a ``time_filter`` block.
            occurred_from: Inclusive lower bound of an occurrence window.
            occurred_to: Inclusive upper bound of an occurrence window. Only
                nodes and chunks whose effective interval overlaps the window
                are returned; undated nodes are excluded under a window.
            include_ledger: Re-admit operational ledger and work-state nodes
                (sessions, executions, tasks, plans), excluded by default.
            include_forage: Set ``True`` to request cross-tree foraging and its
                ``forage`` telemetry block, or ``False`` to disable it. Omit to use
                the server default.
            article_char_limit: Bound each article's ``content`` to this many
                characters by query-aware excerpting (default 6000; 0 =
                unlimited). The response flags ``excerpted``.
            article_min_similarity: Cosine floor for admitted articles
                (default 0 = off).
            explain: Attach per-leg hybrid contributions (``retrieval_legs``)
                to direct nodes. Honored only for unscoped callers.
            ontology: Ontology leg control, ``{"mode": "auto" | "off",
                "schema_id": ...}``. The leg runs only when the server has it
                enabled and the org has an active schema.
            intent: What the caller is doing right now (an agent's task, the
                last turns of a conversation), at most 2,000 characters. Read
                only by the question-aware reranker; never used as a search
                term and never stored.
            rerank: Apply the question-aware rerank to graph-expansion
                candidates. Omitted uses the server default (off).
            known_on: Recorded-time perspective: answer from what had been
                recorded by this moment, of what is still kept. A UTC date
                (``"2026-05-01"``, read as the end of that day) or date-time
                (``"2026-05-01T09:30:00Z"``). Items, links and sources
                recorded later are left out; kept items carry their current
                content, with ``changed_since: True`` when they changed after
                the bound. Deletion and access are today's at every date.
                Composes with ``as_of`` and ``valid_at``, which read world
                time. The response carries a ``known_on`` block. A server with
                the read disabled answers 400 ``known_on_disabled``; a server
                that predates the field ignores it, so this method raises
                ``MindGraphError`` with code ``known_on_ignored`` when the
                echo is missing.
        """
        body: dict[str, Any] = {"query": query}
        if project_uid:
            body["project_uid"] = project_uid
        if node_limit is not None:
            body["node_limit"] = node_limit
        if article_limit is not None:
            body["article_limit"] = article_limit
        if chunk_limit is not None:
            body["chunk_limit"] = chunk_limit
        if node_types:
            body["node_types"] = node_types
        if layer:
            body["layer"] = layer
        if include_graph is not None:
            body["include_graph"] = include_graph
        if min_similarity is not None:
            body["min_similarity"] = min_similarity
        if graph_expansion_limit is not None:
            body["graph_expansion_limit"] = graph_expansion_limit
        if graph_max_depth is not None:
            body["graph_max_depth"] = graph_max_depth
        if valid_at is not None:
            body["valid_at"] = valid_at
        if as_of is not None:
            body["as_of"] = as_of
        if occurred_from is not None:
            body["occurred_from"] = occurred_from
        if occurred_to is not None:
            body["occurred_to"] = occurred_to
        if format is not None:
            body["format"] = format
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if sort is not None:
            body["sort"] = sort
        if retrieval_mode is not None:
            body["retrieval_mode"] = retrieval_mode
        if include_ledger is not None:
            body["include_ledger"] = include_ledger
        if article_char_limit is not None:
            body["article_char_limit"] = article_char_limit
        if article_min_similarity is not None:
            body["article_min_similarity"] = article_min_similarity
        if explain is not None:
            body["explain"] = explain
        if ontology is not None:
            body["ontology"] = ontology
        if intent is not None:
            body["intent"] = intent
        if rerank is not None:
            body["rerank"] = rerank
        if known_on is not None:
            body["known_on"] = known_on
        if include_forage is not None:
            body["include_forage"] = include_forage
        result = self._request("POST", "/retrieve/context", body)
        # A server that predates ``known_on`` ignores the field and answers
        # from today's graph. Refuse that answer rather than return it under a date.
        if known_on is not None:
            echo = result.get("known_on") if isinstance(result, dict) else None
            if not (isinstance(echo, dict) and isinstance(echo.get("date"), str)):
                raise MindGraphError(
                    "POST /retrieve/context ignored known_on: the server does not support the recorded-time read",
                    200,
                    {"code": "known_on_ignored", "retriable": False},
                )
        return result

    def navigate(
        self,
        action: NavigateMove,
        *,
        query: str | None = None,
        source: str | None = None,
        node_types: list[str] | None = None,
        handles: list[str] | None = None,
        relations: list[str] | None = None,
        direction: str | None = None,
        depth: int | None = None,
        window: int | None = None,
        rounds: int | None = None,
        range: tuple[int, int] | list[int] | None = None,
        name: str | None = None,
        token: str | None = None,
        text: str | None = None,
        focus: list[str] | None = None,
        pin: list[str] | None = None,
        drop: list[str] | None = None,
        valid_at: str | None = None,
        budget_tokens: int | None = None,
        limit: int | None = None,
        project_uid: str | None = None,
    ) -> dict[str, Any]:
        """One move of ``POST /navigate``: an agent's read of the graph by handles.

        Listing moves (``search``, ``open``, ``around``, ``follow``, ``walk``,
        ``lookup``, ``more``, ``check``) return ``{move, state, shown,
        more_available, stopped, items, next, token, text, ...}``; ``text`` is
        written for a model to read, and ``next`` lists moves valid from here.
        ``context`` returns the ``/retrieve/context`` response with a
        ``working_set`` block; send ``working_set["token"]`` as ``token`` on the
        session's next ``context`` call. ``more`` takes the ``token`` of the
        previous result. Handles are ``<letter>:<uid>`` (``n:`` item, ``c:``
        source text, ``e:`` entity, ``d:`` document). A listing item may carry
        ``linked``: how many items ``follow`` would list one step out. ``check``
        items carry ``support`` (``verdict``: ``stands``, ``weakened``,
        ``withdrawn``, ``no_support_recorded`` or ``undetermined``; ``chains``;
        ``hop_limit_reached``; ``more_chains``) and ``head`` (``state``:
        ``current``, ``superseded`` with ``heads``, ``cycle`` or
        ``undetermined``). A server older than a move answers 501 with code
        ``move_not_built``.
        """
        fields = {
            "query": query, "source": source, "node_types": node_types,
            "handles": handles, "relations": relations, "direction": direction,
            "depth": depth, "window": window, "rounds": rounds, "range": range,
            "name": name, "token": token, "text": text, "focus": focus,
            "pin": pin, "drop": drop, "valid_at": valid_at,
            "budget_tokens": budget_tokens, "limit": limit, "project_uid": project_uid,
        }
        return self._request("POST", "/navigate", _navigate_body(action, fields))

    def backfill_node_sources(self) -> dict[str, Any]:
        """Backfill node_source provenance from existing ExtractedFrom edges."""
        return self._request("POST", "/backfill/node-sources", {})

    def backfill_anchors(self) -> dict[str, Any]:
        """Backfill citation anchors (source_chunks spans) for existing graphs.

        Returns a background job descriptor (e.g. ``{"job_id": ...}``).
        """
        return self._request("POST", "/backfill/anchors", {})

    def list_jobs(self) -> list[dict[str, Any]]:
        return self._request("GET", "/jobs")

    def get_job(self, job_id: str) -> dict[str, Any]:
        return self._request("GET", f"/jobs/{job_id}")

    def cancel_job(self, job_id: str) -> Any:
        return self._request("POST", f"/jobs/{job_id}/cancel")

    def resume_document(
        self,
        doc_uid: str,
        *,
        layers: Optional[List[str]] = None,
        agent_id: Optional[str] = None,
        reprocess: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Resume ingestion of a document that has failed chunks."""
        body: Dict[str, Any] = {}
        if layers:
            body["layers"] = layers
        if agent_id:
            body["agent_id"] = agent_id
        if reprocess is not None:
            body["reprocess"] = reprocess
        return self._request("POST", f"/ingest/resume/{quote(doc_uid, safe='')}", body)

    def get_document_status(self, document_uid: str) -> DocumentStatus:
        """Read authoritative document readiness status (`document-status.v1`)."""
        path = f"/ingest/document/{quote(document_uid, safe='')}/status"
        raw = self._request("GET", path)
        return validate_document_status_payload(raw, 200)

    def wait_for_document(
        self,
        document_uid: str,
        *,
        attempt_id: Optional[str] = None,
        until: ReadinessDimension = "extraction",
        timeout_ms: int = DEFAULT_WAIT_TIMEOUT_MS,
        interval_ms: int = DEFAULT_WAIT_INTERVAL_MS,
        cancel_event: Optional[threading.Event] = None,
    ) -> DocumentStatus:
        """Poll `GET /ingest/document/{uid}/status` until `until` reaches `"ready"`.

        Strictly read-only: timeout and cancellation never cancel jobs, delete
        documents, or resubmit content.
        """
        pinned, dim, valid_timeout, clamped_interval = validate_wait_params(
            attempt_id=attempt_id,
            until=until,
            timeout_ms=timeout_ms,
            interval_ms=interval_ms,
        )
        path = f"/ingest/document/{quote(document_uid, safe='')}/status"
        return run_wait_for_document_sync(
            document_uid=document_uid,
            path=path,
            attempt_id=pinned,
            until=dim,
            timeout_ms=valid_timeout,
            interval_ms=clamped_interval,
            cancel_event=cancel_event,
            fetch_once=lambda rem_s: self._client.request("GET", path, timeout=rem_s),
        )

    def delete_document(self, uid: str) -> Any:
        """Delete a document and all its chunks and extracted nodes."""
        return self._request("DELETE", f"/ingest/document/{uid}")

    def cleanup_orphans(self) -> Any:
        return self._request("POST", "/ingest/cleanup")

    def embed_all(self) -> Any:
        return self._request("POST", "/ingest/embed-all")

    def clear_graph(self) -> dict[str, Any]:
        """Synchronous standalone clear. In Cloud use start_graph_clear with an owner JWT."""
        return self._request("POST", "/clear", {})

    def get_graph_clear(self, expected: Optional[GraphClearJob] = None) -> Optional[GraphClearJob]:
        """Latest Cloud receipt. Pass the original job to reject an unrelated receipt."""
        return graph_clear_job(
            self._request("GET", "/v1/graph-clear"), 200,
            expected["org_id"] if expected is not None else self._client.headers.get("X-MindGraph-Org"),
            expected["id"] if expected is not None else None,
        )

    def start_graph_clear(
        self, *, expected_org_id: str, acknowledge_irreversible: Literal[True],
    ) -> GraphClearJob:
        """Start an irreversible Cloud clear with an owner JWT. After a lost
        response use get_graph_clear to reconcile. Never resubmit automatically.
        """
        confirm_clear(expected_org_id, acknowledge_irreversible, self._client.headers.get("X-MindGraph-Org"))
        body, previous_id = clear_request(self._request("GET", "/v1/graph-clear"), expected_org_id)
        response = self._request("POST", "/clear", body)
        job = graph_clear_job(response, 202, expected_org_id, previous_id=previous_id)
        assert job is not None
        return job

    # ── Wiki ──────────────────────────────────────────────────────────────

    def list_articles(
        self,
        *,
        article_type: str | None = None,
        covers_node_type: str | None = None,
        search: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> dict[str, Any]:
        """List wiki articles with optional filters."""
        params: dict[str, str] = {}
        if article_type:
            params["article_type"] = article_type
        if covers_node_type:
            params["covers_node_type"] = covers_node_type
        if search:
            params["search"] = search
        if limit is not None:
            params["limit"] = str(limit)
        if offset is not None:
            params["offset"] = str(offset)
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        return self._request("GET", f"/wiki/articles?{qs}" if qs else "/wiki/articles")

    def get_article(self, uid: str) -> dict[str, Any]:
        """Get a single wiki article by UID."""
        return self._request("GET", f"/wiki/article/{uid}")

    def get_article_by_subject(self, subject_uid: str) -> dict[str, Any] | None:
        """Find the article that covers or summarizes a given entity/document UID."""
        try:
            return self._request("GET", f"/wiki/article/by-subject/{subject_uid}")
        except MindGraphError as e:
            if e.status == 404:
                return None
            raise

    def update_article(self, uid: str, content: str) -> dict[str, Any]:
        """Update an article's markdown content (user editing)."""
        return self._request("PATCH", f"/wiki/article/{uid}", {"content": content})

    def compile_document(self, doc_uid: str) -> dict[str, Any]:
        """Trigger wiki compilation for a specific document."""
        return self._request("POST", f"/wiki/compile/{doc_uid}")

    def compile_entity(self, entity_uid: str) -> dict[str, Any]:
        """Trigger wiki compilation for a specific entity."""
        return self._request("POST", f"/wiki/compile/entity/{entity_uid}")

    def compile_all(self) -> dict[str, Any]:
        """Backfill: compile articles for all documents and eligible entities."""
        return self._request("POST", "/wiki/compile/all")

    # ---- Synthesis (Projects) ----

    def signals(
        self,
        project_uid: str,
        *,
        signals: str | None = None,
        target_types: str | None = None,
    ) -> dict[str, Any]:
        """Mine cross-document structural signals for a project's corpus.

        Returns entity bridges, claim hubs, ranked/clustered claim hubs,
        theory support gaps, concept clusters, analogy candidates, and
        dialectical pairs. Blocking; no LLM calls.

        Args:
            project_uid: UID of the Project node.
            signals: Comma-separated subset of signal names to compute
                (e.g. ``"clustered_claim_hubs,dialectical_pairs"``). If
                omitted, all signals run.
            target_types: Comma-separated node types filter for
                ``entity_bridges`` and ``claim_hubs``.
        """
        params: dict[str, str] = {}
        if signals is not None:
            params["signals"] = signals
        if target_types is not None:
            params["target_types"] = target_types
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        path = f"/synthesis/signals/{project_uid}"
        if qs:
            path = f"{path}?{qs}"
        return self._request("GET", path)

    def run_synthesis(self, project_uid: str) -> dict[str, Any]:
        """Spawn a background synthesis job for a project.

        Mines signals, selects top idea clusters, runs LLM synthesis,
        and persists candidate Article nodes linked via ``Covers`` edges.

        Returns ``{"job_id": str}``; poll with :meth:`get_job`.
        """
        return self._request("POST", f"/synthesis/run/{project_uid}")

    # ========================================================================
    # Operational Ontology Layer (Layer 7)
    # ========================================================================

    # ---- Schema management (cloud Postgres) ----

    def list_ontology_schemas(self) -> dict[str, Any]:
        """List ontology schemas for the authenticated org."""
        return self._request("GET", "/v1/ontology/schemas")

    def get_ontology_schema(self, schema_id: str) -> dict[str, Any]:
        """Get one schema with object, relation, and Series bindings."""
        return self._request("GET", f"/v1/ontology/schemas/{schema_id}")

    def create_ontology_series_binding(
        self, schema_id: str, **binding: Any
    ) -> dict[str, Any]:
        """Create a schema-level SQL binding for dense measurements."""
        from urllib.parse import quote

        return self._request(
            "POST",
            f"/v1/ontology/schemas/{quote(schema_id, safe='')}/series-bindings",
            binding,
        )

    def sync_ontology_series_binding(
        self, binding_id: str, mode: str = "incremental"
    ) -> dict[str, Any]:
        """Start an unmetered connector Series synchronization job."""
        from urllib.parse import quote

        return self._request(
            "POST",
            f"/v1/ontology/series-bindings/{quote(binding_id, safe='')}/sync",
            {"mode": mode},
        )

    def archive_ontology_series_binding(
        self, schema_id: str, binding_id: str
    ) -> None:
        """Archive a schema-level Series binding."""
        from urllib.parse import quote

        self._request(
            "DELETE",
            f"/v1/ontology/schemas/{quote(schema_id, safe='')}/series-bindings/"
            f"{quote(binding_id, safe='')}",
        )

    def create_ontology_schema(
        self, *, name: str, description: str | None = None
    ) -> dict[str, Any]:
        """Create a draft schema."""
        body: dict[str, Any] = {"name": name}
        if description is not None:
            body["description"] = description
        return self._request("POST", "/v1/ontology/schemas", body)

    def update_ontology_schema(self, schema_id: str, **kwargs: Any) -> dict[str, Any]:
        """Update a draft schema's name or description."""
        return self._request("PATCH", f"/v1/ontology/schemas/{schema_id}", kwargs)

    def activate_ontology_schema(self, schema_id: str) -> dict[str, Any]:
        """Mark a draft schema active. Auto-deprecates the previous active schema."""
        return self._request("POST", f"/v1/ontology/schemas/{schema_id}/activate")

    def deprecate_ontology_schema(self, schema_id: str) -> dict[str, Any]:
        return self._request("POST", f"/v1/ontology/schemas/{schema_id}/deprecate")

    def archive_ontology_schema(self, schema_id: str) -> dict[str, Any]:
        """Soft-delete (archive) a schema."""
        return self._request("DELETE", f"/v1/ontology/schemas/{schema_id}")

    def propose_ontology_schema(self, **kwargs: Any) -> dict[str, Any]:
        """Kick off an LLM-driven schema proposal.

        Returns ``{"schema_id": str, "job_id": str}`` immediately; poll
        ``get_ontology_schema(schema_id)`` for progressive state.

        Recognized kwargs: description, template_hint, source_uids,
        source_documents, target_use_case, example_objects, example_queries,
        desired_workflows, parent_schema_id.
        """
        return self._request("POST", "/v1/ontology/propose-schema", kwargs)

    def test_ontology_schema(
        self, schema_id: str, *, example_queries: list[str] | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if example_queries is not None:
            body["example_queries"] = example_queries
        return self._request("POST", f"/v1/ontology/schemas/{schema_id}/test", body)

    # ---- Sub-resources ----

    def add_ontology_object_type(self, schema_id: str, **kwargs: Any) -> dict[str, Any]:
        """Create an object type on a schema.

        Recognized kwargs: name (required), display_name, description, fields,
        required_fields, identity_fields, aliases, examples, extraction_hints,
        default_confidence, review_policy, backing.

        `backing` binds the type to an external source (the semantic-contract
        mapping). Omit it for extracted/authored types. SQL example::

            backing={
                "kind": "sql",
                "sources": [{
                    "connection_ref": "conn_1",
                    "table": "customers",
                    "key": "id",
                    "field_map": {"name": {"column": "full_name", "mode": "indexed"}},
                }],
                "primary_key": "id",
                "title_field": "name",
                "sync": {"mode": "incremental", "cursor_column": "updated_at"},
            }
        """
        return self._request(
            "POST", f"/v1/ontology/schemas/{schema_id}/object-types", kwargs
        )

    def update_ontology_object_type(
        self, schema_id: str, type_id: str, **kwargs: Any
    ) -> dict[str, Any]:
        return self._request(
            "PATCH",
            f"/v1/ontology/schemas/{schema_id}/object-types/{type_id}",
            kwargs,
        )

    def delete_ontology_object_type(
        self, schema_id: str, type_id: str
    ) -> dict[str, Any]:
        return self._request(
            "DELETE",
            f"/v1/ontology/schemas/{schema_id}/object-types/{type_id}",
        )

    def add_ontology_relation_type(
        self, schema_id: str, **kwargs: Any
    ) -> dict[str, Any]:
        return self._request(
            "POST", f"/v1/ontology/schemas/{schema_id}/relation-types", kwargs
        )

    def update_ontology_relation_type(
        self, schema_id: str, type_id: str, **kwargs: Any
    ) -> dict[str, Any]:
        return self._request(
            "PATCH",
            f"/v1/ontology/schemas/{schema_id}/relation-types/{type_id}",
            kwargs,
        )

    def delete_ontology_relation_type(
        self, schema_id: str, type_id: str
    ) -> dict[str, Any]:
        return self._request(
            "DELETE",
            f"/v1/ontology/schemas/{schema_id}/relation-types/{type_id}",
        )

    def analyze_ontology_semantic_guidance(self, schema_id: str) -> dict[str, Any]:
        """Generate inert semantic classifications for individual human review."""
        return self._request(
            "POST",
            f"/v1/ontology/schemas/{schema_id}/semantic-guidance/analyze",
            {},
        )

    def audit_ontology_duplicates(self, schema_id: str) -> dict[str, Any]:
        """Run a read-only exact-identity collision audit; never merge graph data."""
        return self._request(
            "POST", f"/v1/ontology/schemas/{schema_id}/duplicates/audit", {}
        )

    # ---- Proposals ----

    def list_ontology_proposals(
        self,
        *,
        status: str | None = None,
        schema_id: str | None = None,
        object_type: str | None = None,
        proposal_type: str | None = None,
        extract_job_id: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> dict[str, Any]:
        params: dict[str, str] = {}
        if status is not None:
            params["status"] = status
        if schema_id is not None:
            params["schema_id"] = schema_id
        if object_type is not None:
            params["object_type"] = object_type
        if proposal_type is not None:
            params["proposal_type"] = proposal_type
        if extract_job_id is not None:
            params["extract_job_id"] = extract_job_id
        if limit is not None:
            params["limit"] = str(limit)
        if offset is not None:
            params["offset"] = str(offset)
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        path = "/v1/ontology/proposals"
        if qs:
            path = f"{path}?{qs}"
        return self._request("GET", path)

    def get_ontology_proposal(self, proposal_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1/ontology/proposals/{proposal_id}")

    def patch_ontology_proposal(
        self, proposal_id: str, *, edits: dict[str, Any]
    ) -> dict[str, Any]:
        return self._request(
            "PATCH", f"/v1/ontology/proposals/{proposal_id}", {"edits": edits}
        )

    def approve_ontology_proposal(
        self,
        proposal_id: str,
        *,
        feedback: str | None = None,
        edits: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if feedback is not None:
            body["feedback"] = feedback
        if edits is not None:
            body["edits"] = edits
        return self._request(
            "POST", f"/v1/ontology/proposals/{proposal_id}/approve", body
        )

    def reject_ontology_proposal(
        self, proposal_id: str, reason: str | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if reason is not None:
            body["reason"] = reason
        return self._request(
            "POST", f"/v1/ontology/proposals/{proposal_id}/reject", body
        )

    def apply_ontology_proposal(self, proposal_id: str) -> dict[str, Any]:
        """Force-apply an approved proposal (idempotent retry for a stuck row)."""
        return self._request("POST", f"/v1/ontology/proposals/{proposal_id}/apply")

    def batch_approve_ontology_proposals(
        self, ids: list[str], feedback: str | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"ids": ids}
        if feedback is not None:
            body["feedback"] = feedback
        return self._request("POST", "/v1/ontology/proposals/batch-approve", body)

    def batch_reject_ontology_proposals(
        self, ids: list[str], reason: str | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"ids": ids}
        if reason is not None:
            body["reason"] = reason
        return self._request("POST", "/v1/ontology/proposals/batch-reject", body)

    def list_ontology_tools(self) -> dict[str, Any]:
        """Read-only agent tool manifest for the org's active ontology schema(s).

        Returns ``{"tools": [...]}`` — per active object type, descriptors for
        ``search_<objs>`` / ``get_<obj>`` / ``summarize_<obj>`` that an MCP
        server (or your own agent loop) renders into tools and dispatches into
        the ``/ontology`` read endpoints. ``summarize_<obj>`` returns the object
        — whether mapped from a connected SQL database or extracted from
        documents — plus its cognitive context (claims, risks, decisions).
        """
        return self._request("GET", "/v1/ontology/tools")

    # ---- Retrieval (graph server) ----

    def query_ontology(
        self, *, query: str, schema_id: str, **kwargs: Any
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"query": query, "schema_id": schema_id}
        body.update(kwargs)
        return self._request("POST", "/ontology/query", body)

    def query_domain_structured(self, request: dict[str, Any]) -> dict[str, Any]:
        """Run a closed, schema-validated structured ontology query.

        Supports relation paths, field predicates, provenance, and deterministic
        aggregates such as ``weighted_scorecard``.
        """
        return self._request("POST", "/ontology/query/structured", request)

    def get_domain_object(
        self,
        uid: str,
        *,
        schema_id: str | None = None,
        object_type: str | None = None,
        project_uid: str | None = None,
    ) -> dict[str, Any]:
        from urllib.parse import quote, urlencode

        params = {
            key: value
            for key, value in {
                "schema_id": schema_id,
                "object_type": object_type,
                "project_uid": project_uid,
            }.items()
            if value is not None
        }
        suffix = f"?{urlencode(params)}" if params else ""
        return self._request(
            "GET", f"/ontology/object/{quote(uid, safe='')}{suffix}"
        )

    def get_domain_object_context(
        self,
        uid: str,
        *,
        depth: int = 2,
        schema_id: str | None = None,
        object_type: str | None = None,
        project_uid: str | None = None,
    ) -> dict[str, Any]:
        from urllib.parse import quote, urlencode

        params: dict[str, str | int] = {"depth": depth}
        if schema_id is not None:
            params["schema_id"] = schema_id
        if object_type is not None:
            params["object_type"] = object_type
        if project_uid is not None:
            params["project_uid"] = project_uid
        return self._request(
            "GET",
            f"/ontology/object/{quote(uid, safe='')}/context?{urlencode(params)}",
        )

    def get_domain_object_history(self, uid: str) -> dict[str, Any]:
        from urllib.parse import quote

        return self._request(
            "GET", f"/ontology/object/{quote(uid, safe='')}/history"
        )

    def list_domain_objects(
        self,
        *,
        schema_id: str,
        object_type: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
        sort: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, str] = {"schema_id": schema_id}
        if object_type is not None:
            params["object_type"] = object_type
        if limit is not None:
            params["limit"] = str(limit)
        if offset is not None:
            params["offset"] = str(offset)
        if sort is not None:
            params["sort"] = sort
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        return self._request("GET", f"/ontology/objects?{qs}")

    def search_domain_objects(self, query: str, **kwargs: Any) -> dict[str, Any]:
        """Hybrid (FTS + semantic) search over domain objects.

        Recognized kwargs: schema_id, object_types, limit.
        Returns ``{"items": [{"object": ..., "score": float}]}``.
        """
        body: dict[str, Any] = {"query": query}
        body.update(kwargs)
        return self._request("POST", "/ontology/objects/search", body)

    def link_domain_objects(
        self,
        *,
        from_uid: str,
        to_uid: str,
        relation_type: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "action": "create",
            "from_uid": from_uid,
            "to_uid": to_uid,
            "relation_type": relation_type,
        }
        body.update(kwargs)
        return self._request("POST", "/ontology/relation", body)

    def ontology_stats(
        self, schema_id: str, sample: int | None = None
    ) -> dict[str, Any]:
        """Per-object-type coverage stats for a schema (C2f): field fill rates
        (with a ``near_empty`` flag below 5%) and identity collisions, over a
        bounded per-type sample (default 500, max 2000).
        """
        qs = f"schema_id={schema_id}"
        if sample is not None:
            qs += f"&sample={sample}"
        return self._request("GET", f"/ontology/stats?{qs}")

    def create_domain_object(
        self,
        *,
        schema_id: str,
        object_type: str,
        canonical_name: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Create a domain object by hand (auto-approved).

        Returns ``{"uid": ..., "proposal_id": ...}``. Raises on 409 if an
        object of the same type + canonical_name already exists, unless
        ``allow_duplicate=True`` is passed. The schema identity key remains
        enforced. Extra kwargs (``fields``, ``aliases``, ``identity``,
        ``confidence``) pass through.
        """
        body: dict[str, Any] = {
            "schema_id": schema_id,
            "object_type": object_type,
            "canonical_name": canonical_name,
        }
        body.update(kwargs)
        return self._request("POST", "/v1/ontology/objects", body)

    def update_domain_object(
        self,
        uid: str,
        *,
        expected_version: int,
        reason: str,
        canonical_name: str | None = None,
        fields: dict[str, Any] | None = None,
        unset_fields: list[str] | None = None,
        aliases: list[str] | None = None,
        confidence: float | None = None,
    ) -> dict[str, Any]:
        """Schema-validated authored update with optimistic concurrency.

        Identity fields are immutable. ``fields`` is a patch; use
        ``unset_fields`` to remove optional values. ``reason`` is retained in
        the ontology proposal audit ledger.
        """
        from urllib.parse import quote

        body: dict[str, Any] = {
            "expected_version": expected_version,
            "reason": reason,
        }
        if canonical_name is not None:
            body["canonical_name"] = canonical_name
        if fields is not None:
            body["fields"] = fields
        if unset_fields is not None:
            body["unset_fields"] = unset_fields
        if aliases is not None:
            body["aliases"] = aliases
        if confidence is not None:
            body["confidence"] = confidence
        return self._request(
            "PATCH", f"/v1/ontology/objects/{quote(uid, safe='')}", body
        )

    def ontology_snapshot(
        self,
        schema_id: str,
        *,
        project_uid: str | None = None,
        object_types: list[str] | None = None,
        since_revision: int | None = None,
        expected_tombstone_generation: int | None = None,
        fail_closed_on_tombstone: bool = False,
        recorded_us_lte: int | None = None,
        include_relations: bool = True,
        clearance_tier: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Fetch a consistent ontology snapshot or incremental delta via ``POST /v1/ontology/snapshot``."""
        body = _ontology_snapshot_body(
            schema_id,
            project_uid=project_uid,
            object_types=object_types,
            since_revision=since_revision,
            expected_tombstone_generation=expected_tombstone_generation,
            fail_closed_on_tombstone=fail_closed_on_tombstone,
            recorded_us_lte=recorded_us_lte,
            include_relations=include_relations,
            clearance_tier=clearance_tier,
            limit=limit,
        )
        return self._request("POST", "/v1/ontology/snapshot", body)

    def create_domain_objects_batch(
        self,
        *,
        schema_id: str,
        objects: list[dict[str, Any]],
        project_uid: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Create multiple domain objects in a single batch via ``POST /v1/ontology/objects/batch``."""
        body = _create_domain_objects_batch_body(
            schema_id=schema_id,
            objects=objects,
            project_uid=project_uid,
            reason=reason,
        )
        return self._request("POST", "/v1/ontology/objects/batch", body)

    def create_domain_relation(
        self,
        *,
        schema_id: str,
        relation_type: str,
        from_uid: str,
        to_uid: str,
        fields: dict[str, Any] | None = None,
        confidence: float | None = None,
        project_uid: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Create a directed domain relation via ``POST /v1/ontology/relations``."""
        body = _create_domain_relation_body(
            schema_id=schema_id,
            relation_type=relation_type,
            from_uid=from_uid,
            to_uid=to_uid,
            fields=fields,
            confidence=confidence,
            project_uid=project_uid,
            extra=kwargs,
        )
        return self._request("POST", "/v1/ontology/relations", body)

    # ---- Extraction ----

    def extract_ontology(
        self,
        *,
        ontology_schema_id: str,
        source_uids: list[str],
        mode: str | None = None,
    ) -> dict[str, Any]:
        """Batch-extract ontology objects from existing documents/chunks.

        ``mode`` is one of ``"propose_only"``, ``"respect_policies"`` (server
        default), or ``"force_auto_apply"``. Omit to let the server pick.
        """
        body: dict[str, Any] = {
            "ontology_schema_id": ontology_schema_id,
            "source_uids": source_uids,
        }
        if mode is not None:
            body["mode"] = mode
        return self._request("POST", "/ontology/extract", body)


class AsyncMindGraph:
    """Async client for MindGraph document, traversal and Cloud graph clear APIs."""

    def __init__(
        self,
        base_url: str,
        *,
        api_key: Optional[str] = None,
        jwt: Optional[str] = None,
        org_id: Optional[str] = None,
        timeout: float = 30.0,
        max_retries: int = 3,
        retry_backoff: float = 1.0,
    ):
        self.base_url = base_url.rstrip("/")
        self._max_retries = max_retries
        self._retry_backoff = retry_backoff
        if isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 0:
            raise ValueError("max_retries must be a non-negative integer")
        if not math.isfinite(retry_backoff) or retry_backoff < 0:
            raise ValueError("retry_backoff must be finite and non-negative")
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        elif jwt:
            headers["Authorization"] = f"Bearer {jwt}"
        if org_id:
            headers["X-MindGraph-Org"] = org_id
        self._client = httpx.AsyncClient(
            base_url=self.base_url, headers=headers, timeout=timeout
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> AsyncMindGraph:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.aclose()

    async def _request(self, method: str, path: str, json: Any = None) -> Any:
        json = deepcopy(json)
        retry_safe = can_retry_request(method, path, json)
        last_error: Optional[MindGraphError] = None
        for attempt in range(self._max_retries + 1):
            resp = await self._client.request(method, path, json=json)
            if resp.status_code >= 400:
                try:
                    body = resp.json()
                except Exception:
                    body = resp.text
                err = MindGraphError(
                    f"{method} {path} failed: {resp.status_code}",
                    resp.status_code,
                    body,
                )
                if (
                    resp.status_code == 503
                    and retry_safe
                    and err.retriable is not False
                    and err.code not in TERMINAL_CODES
                    and attempt < self._max_retries
                ):
                    last_error = err
                    delay = retry_delay(
                        resp.headers.get("retry-after"), self._retry_backoff, attempt
                    )
                    await asyncio.sleep(delay)
                    continue
                raise err
            if path == "/v1/graph-clear":
                return clear_response(resp, 200)
            if path == "/clear" and isinstance(json, dict) and json.get("background"):
                return clear_response(resp, 202)
            if not resp.content:
                return None
            return resp.json()
        raise last_error  # type: ignore[misc]

    async def get_job(self, job_id: str) -> Dict[str, Any]:
        return await self._request("GET", f"/jobs/{quote(job_id, safe='')}")

    async def get_graph_clear(self, expected: Optional[GraphClearJob] = None) -> Optional[GraphClearJob]:
        """Latest Cloud receipt. Pass the original job to reject an unrelated receipt."""
        return graph_clear_job(
            await self._request("GET", "/v1/graph-clear"), 200,
            expected["org_id"] if expected is not None else self._client.headers.get("X-MindGraph-Org"),
            expected["id"] if expected is not None else None,
        )

    async def start_graph_clear(
        self, *, expected_org_id: str, acknowledge_irreversible: Literal[True],
    ) -> GraphClearJob:
        """Start an irreversible Cloud clear with an owner JWT. After a lost
        response use get_graph_clear to reconcile. Never resubmit automatically.
        """
        confirm_clear(expected_org_id, acknowledge_irreversible, self._client.headers.get("X-MindGraph-Org"))
        body, previous_id = clear_request(await self._request("GET", "/v1/graph-clear"), expected_org_id)
        response = await self._request("POST", "/clear", body)
        job = graph_clear_job(response, 202, expected_org_id, previous_id=previous_id)
        assert job is not None
        return job

    async def epistemic_support(
        self,
        uid: str,
        *,
        k: int = 3,
        max_hops: int = 6,
    ) -> Dict[str, Any]:
        """EA7 Use 2: weighted epistemic support chains & alternative-proof survival."""
        return await self._request(
            "POST",
            "/traverse",
            {
                "action": "epistemic_support",
                "start_uid": uid,
                "k": k,
                "max_hops": max_hops,
            },
        )

    async def forage(
        self,
        query: str,
        *,
        k: int | None = None,
        inhibit_invalidated: bool | None = None,
        inhibit_superseded: bool | None = None,
        max_bridge_degree: int | None = None,
        min_anchor_score: float | None = None,
        hnsw_max_dist: float | None = None,
        recorded_by: float | None = None,
        occurred_before: str | None = None,
    ) -> Dict[str, Any]:
        """Cross-tree recursive-Datalog memory foraging (`POST /retrieve` `action="forage"`)."""
        body: dict[str, Any] = {"action": "forage", "query": query}
        if k is not None:
            body["k"] = k
        if inhibit_invalidated is not None:
            body["inhibit_invalidated"] = inhibit_invalidated
        if inhibit_superseded is not None:
            body["inhibit_superseded"] = inhibit_superseded
        if max_bridge_degree is not None:
            body["max_bridge_degree"] = max_bridge_degree
        if min_anchor_score is not None:
            body["min_anchor_score"] = min_anchor_score
        if hnsw_max_dist is not None:
            body["hnsw_max_dist"] = hnsw_max_dist
        if recorded_by is not None:
            body["recorded_by"] = recorded_by
        if occurred_before is not None:
            body["occurred_before"] = occurred_before
        return await self._request("POST", "/retrieve", body)

    async def pareto_paths(
        self,
        uid: str,
        *,
        end_uid: str | None = None,
        max_hops: int | None = None,
        reference_time: float | None = None,
    ) -> Dict[str, Any]:
        """Multi-objective Pareto skyline reachability (`POST /traverse` `action="pareto_paths"`)."""
        body: dict[str, Any] = {"action": "pareto_paths", "start_uid": uid}
        if end_uid is not None:
            body["end_uid"] = end_uid
        if max_hops is not None:
            body["max_hops"] = max_hops
        if reference_time is not None:
            body["reference_time"] = reference_time
        return await self._request("POST", "/traverse", body)

    async def atms_support(
        self,
        uid: str,
        *,
        target_uids: list[str] | None = None,
        max_hops: int | None = None,
    ) -> Dict[str, Any]:
        """Native ATMS minimal-environment truth maintenance (`POST /traverse` `action="atms_support"`)."""
        body: dict[str, Any] = {"action": "atms_support", "start_uid": uid}
        if target_uids is not None:
            body["target_uids"] = target_uids
        if max_hops is not None:
            body["max_hops"] = max_hops
        return await self._request("POST", "/traverse", body)

    async def detect_cycles(
        self,
        uid: str,
        *,
        target_uids: list[str] | None = None,
        edge_types: list[str] | None = None,
        max_hops: int | None = None,
    ) -> Dict[str, Any]:
        """Native `<~ StronglyConnectedComponents` cycle detection (`POST /traverse` `action="cycles"`)."""
        body: dict[str, Any] = {"action": "cycles", "start_uid": uid}
        if target_uids is not None:
            body["target_uids"] = target_uids
        if edge_types is not None:
            body["edge_types"] = edge_types
        if max_hops is not None:
            body["max_hops"] = max_hops
        return await self._request("POST", "/traverse", body)

    async def thematic_highways(
        self,
        uid: str,
        *,
        k: int | None = None,
        max_distance: float | None = None,
    ) -> Dict[str, Any]:
        """Upper-layer HNSW thematic highway neighbors (`POST /traverse` `action="thematic_highways"`)."""
        body: dict[str, Any] = {"action": "thematic_highways", "start_uid": uid}
        if k is not None:
            body["k"] = k
        if max_distance is not None:
            body["max_distance"] = max_distance
        return await self._request("POST", "/traverse", body)

    async def navigate(
        self,
        action: NavigateMove,
        *,
        query: str | None = None,
        source: str | None = None,
        node_types: list[str] | None = None,
        handles: list[str] | None = None,
        relations: list[str] | None = None,
        direction: str | None = None,
        depth: int | None = None,
        window: int | None = None,
        rounds: int | None = None,
        range: tuple[int, int] | list[int] | None = None,
        name: str | None = None,
        token: str | None = None,
        text: str | None = None,
        focus: list[str] | None = None,
        pin: list[str] | None = None,
        drop: list[str] | None = None,
        valid_at: str | None = None,
        budget_tokens: int | None = None,
        limit: int | None = None,
        project_uid: str | None = None,
    ) -> dict[str, Any]:
        """One move of ``POST /navigate``; see :meth:`MindGraph.navigate`."""
        fields = {
            "query": query, "source": source, "node_types": node_types,
            "handles": handles, "relations": relations, "direction": direction,
            "depth": depth, "window": window, "rounds": rounds, "range": range,
            "name": name, "token": token, "text": text, "focus": focus,
            "pin": pin, "drop": drop, "valid_at": valid_at,
            "budget_tokens": budget_tokens, "limit": limit, "project_uid": project_uid,
        }
        return await self._request("POST", "/navigate", _navigate_body(action, fields))

    async def resume_document(
        self,
        doc_uid: str,
        *,
        layers: Optional[List[str]] = None,
        agent_id: Optional[str] = None,
        reprocess: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Resume ingestion of a document that has failed chunks."""
        body: Dict[str, Any] = {}
        if layers:
            body["layers"] = layers
        if agent_id:
            body["agent_id"] = agent_id
        if reprocess is not None:
            body["reprocess"] = reprocess
        return await self._request(
            "POST", f"/ingest/resume/{quote(doc_uid, safe='')}", body
        )

    async def get_document_status(self, document_uid: str) -> DocumentStatus:
        """Read authoritative document readiness status (`document-status.v1`)."""
        path = f"/ingest/document/{quote(document_uid, safe='')}/status"
        raw = await self._request("GET", path)
        return validate_document_status_payload(raw, 200)

    async def wait_for_document(
        self,
        document_uid: str,
        *,
        attempt_id: Optional[str] = None,
        until: ReadinessDimension = "extraction",
        timeout_ms: int = DEFAULT_WAIT_TIMEOUT_MS,
        interval_ms: int = DEFAULT_WAIT_INTERVAL_MS,
        cancel_event: Union[asyncio.Event, threading.Event, None] = None,
    ) -> DocumentStatus:
        """Async poll of `GET /ingest/document/{uid}/status` until `until` reaches `"ready"`.

        Strictly read-only: timeout and cancellation never cancel jobs, delete
        documents, or resubmit content.
        """
        pinned, dim, valid_timeout, clamped_interval = validate_wait_params(
            attempt_id=attempt_id,
            until=until,
            timeout_ms=timeout_ms,
            interval_ms=interval_ms,
        )
        path = f"/ingest/document/{quote(document_uid, safe='')}/status"
        return await run_wait_for_document_async(
            document_uid=document_uid,
            path=path,
            attempt_id=pinned,
            until=dim,
            timeout_ms=valid_timeout,
            interval_ms=clamped_interval,
            cancel_event=cancel_event,
            fetch_once=lambda rem_s: self._client.request("GET", path, timeout=rem_s),
        )

    # ---- Governed Skills (POST /action/skill) ----

    async def create_skill(
        self,
        *,
        name: str,
        description: str,
        content: str,
        skill_source: str = "authored",
        summary: str | None = None,
        space_uid: str | None = None,
        step_uses: list[str] | None = None,
        agent_id: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Create a governed skill candidate via ``POST /action/skill``."""
        body = _create_skill_body(
            name=name,
            description=description,
            content=content,
            skill_source=skill_source,
            summary=summary,
            space_uid=space_uid,
            step_uses=step_uses,
            agent_id=agent_id,
            extra=kwargs,
        )
        return await self._request("POST", "/action/skill", body)

    async def update_skill(
        self,
        uid: str,
        *,
        description: str | None = None,
        content: str | None = None,
        summary: str | None = None,
        step_uses: list[str] | None = None,
        expected_content_hash: str | None = None,
        agent_id: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Update a governed skill candidate via ``POST /action/skill``."""
        body = _update_skill_body(
            uid,
            description=description,
            content=content,
            summary=summary,
            step_uses=step_uses,
            expected_content_hash=expected_content_hash,
            agent_id=agent_id,
            extra=kwargs,
        )
        return await self._request("POST", "/action/skill", body)

    async def set_skill_status(
        self,
        uid: str,
        *,
        status: str,
        expected_content_hash: str | None = None,
        status_reason: str | None = None,
        agent_id: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Transition a governed skill's review status via ``POST /action/skill``."""
        body = _set_skill_status_body(
            uid,
            status=status,
            expected_content_hash=expected_content_hash,
            status_reason=status_reason,
            agent_id=agent_id,
            extra=kwargs,
        )
        return await self._request("POST", "/action/skill", body)

    async def get_skill(
        self,
        *,
        uid: str | None = None,
        name: str | None = None,
        space_uid: str | None = None,
    ) -> dict[str, Any]:
        """Fetch a governed skill by ``uid`` or ``name`` via ``POST /action/skill``."""
        body = _get_skill_body(uid=uid, name=name, space_uid=space_uid)
        return await self._request("POST", "/action/skill", body)

    async def list_skills(
        self,
        *,
        status: str | None = None,
        granted_to: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> dict[str, Any]:
        """List governed skills via ``POST /action/skill``."""
        body = _list_skills_body(
            status=status,
            granted_to=granted_to,
            limit=limit,
            offset=offset,
        )
        return await self._request("POST", "/action/skill", body)

    # ---- Ontology Snapshot, Batch Write & Relations ----

    async def ontology_snapshot(
        self,
        schema_id: str,
        *,
        project_uid: str | None = None,
        object_types: list[str] | None = None,
        since_revision: int | None = None,
        expected_tombstone_generation: int | None = None,
        fail_closed_on_tombstone: bool = False,
        recorded_us_lte: int | None = None,
        include_relations: bool = True,
        clearance_tier: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        """Fetch a consistent ontology snapshot or incremental delta via ``POST /v1/ontology/snapshot``."""
        body = _ontology_snapshot_body(
            schema_id,
            project_uid=project_uid,
            object_types=object_types,
            since_revision=since_revision,
            expected_tombstone_generation=expected_tombstone_generation,
            fail_closed_on_tombstone=fail_closed_on_tombstone,
            recorded_us_lte=recorded_us_lte,
            include_relations=include_relations,
            clearance_tier=clearance_tier,
            limit=limit,
        )
        return await self._request("POST", "/v1/ontology/snapshot", body)

    async def create_domain_objects_batch(
        self,
        *,
        schema_id: str,
        objects: list[dict[str, Any]],
        project_uid: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Create multiple domain objects in a single batch via ``POST /v1/ontology/objects/batch``."""
        body = _create_domain_objects_batch_body(
            schema_id=schema_id,
            objects=objects,
            project_uid=project_uid,
            reason=reason,
        )
        return await self._request("POST", "/v1/ontology/objects/batch", body)

    async def create_domain_relation(
        self,
        *,
        schema_id: str,
        relation_type: str,
        from_uid: str,
        to_uid: str,
        fields: dict[str, Any] | None = None,
        confidence: float | None = None,
        project_uid: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Create a directed domain relation via ``POST /v1/ontology/relations``."""
        body = _create_domain_relation_body(
            schema_id=schema_id,
            relation_type=relation_type,
            from_uid=from_uid,
            to_uid=to_uid,
            fields=fields,
            confidence=confidence,
            project_uid=project_uid,
            extra=kwargs,
        )
        return await self._request("POST", "/v1/ontology/relations", body)


__all__ = [
    "AboutProps",
    "AboutRole",
    "AsyncMindGraph",
    "AttemptState",
    "CausesProps",
    "DOCUMENT_STATUS_CONTRACT",
    "DepictsProps",
    "DimensionState",
    "DocumentIncompleteError",
    "DocumentStatus",
    "DocumentStatusError",
    "DocumentStatusReadiness",
    "DocumentSupersededError",
    "DocumentWaitCancelledError",
    "DocumentWaitTimeoutError",
    "ExhibitKind",
    "ExhibitOfProps",
    "ExhibitProps",
    "GraphClearJob",
    "MindGraph",
    "MindGraphError",
    "ReadinessDimension",
    "ReadinessNotRequestedError",
    "ReadinessUnknownError",
    "SkillDistillProps",
    "ValidationError",
]
