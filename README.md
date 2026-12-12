# mindgraph

## Scoped memory API

Requires a server advertising `memory.v1` and an SDK build exposing `memory()`.
The bound Space selects within your credential's access; it grants no access.

```python
memory = client.memory(space_uid="space:project:alpha")
if "memory.v1" not in client.contracts()["contracts"]:
    raise RuntimeError("memory.v1 unavailable")
memory.remember("Use the staging cluster", custom_id="deploy-target")
context = memory.context(query="Which cluster?", format="text", max_tokens=1000)
profile = memory.profile(format="text")
page = memory.list(limit=20)
memory.forget(custom_id="deploy-target")
```

`include_org_space=True` explicitly adds permitted organization knowledge to
context/profile. `project_uid` intersects reads with Project source membership.
Inspect `complete`, `omitted`, `unavailable` and the named estimated-token budget.
List cursors use live UID order. Keys are Space-local and separate from legacy
organization-wide keys. Forget affects one node; cascade is unsupported. Failures
never silently fall back to a legacy endpoint. See the [Memory API guide](https://mindgraph.cloud/docs/memory).


[![PyPI](https://img.shields.io/pypi/v/mindgraph-sdk)](https://pypi.org/project/mindgraph-sdk/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Python client for the [MindGraph Cloud](https://mindgraph.cloud) API — a structured semantic memory graph for AI agents.

## Install

```bash
pip install mindgraph-sdk
```

## Quick Start

```python
from mindgraph import MindGraph

with MindGraph("https://api.mindgraph.cloud", api_key="mg_...") as graph:
    # Add a node
    node = graph.add_node(
        label="User prefers dark mode",
        node_type="Preference",
    )

    # Search
    results = graph.search("what does the user prefer?")

    # Connect knowledge
    graph.add_link(
        from_uid=node["uid"],
        to_uid="user_abc",
        edge_type="BelongsTo",
    )
```

## API Reference

### Constructor

```python
MindGraph(base_url, *, api_key=None, jwt=None, timeout=30.0)
```

Supports context manager protocol (`with` statement) for automatic cleanup.

### Reality Layer

| Method | Description |
|--------|-------------|
| `capture(**kwargs)` | Capture a source, snippet, or observation |
| `entity(**kwargs)` | Create, alias, resolve, or merge entities |
| `series(**kwargs)` | Call the time-series action surface directly |
| `create_series` / `append_series` / `series_window` | Create a Series, append sourced points, and page through a bounded time window |
| `aggregate_series` / `latest_series` / `list_series_for_entity` | Read bounded aggregates, cached latest values, and an entity's Series |
| `batch_latest_series` / `batch_aggregate_series` / `delete_series` | Compare Series across entities or tombstone a Series and its points |
| `find_or_create_entity(label, props?, agent_id?)` | Convenience: create or find an entity by label (generic fallback) |
| `find_or_create_person(label, props?, agent_id?)` | Find or create a Person entity |
| `find_or_create_organization(label, props?, agent_id?)` | Find or create an Organization entity |
| `find_or_create_nation(label, props?, agent_id?)` | Find or create a Nation entity |
| `find_or_create_event(label, props?, agent_id?)` | Find or create an Event entity |
| `find_or_create_place(label, props?, agent_id?)` | Find or create a Place entity |
| `find_or_create_concept(label, props?, agent_id?)` | Find or create a Concept entity |
| `add_claim(label, content, confidence?, agent_id?)` | Add a Claim node via the argument endpoint |
| `add_evidence(label, description, agent_id?)` | Add an Evidence node attached to a claim |
| `add_observation(label, description, agent_id?)` | Add an Observation node |

**Typed entity example:**

```python
person = graph.find_or_create_person("Marie Curie", props={"nationality": "Polish"})
org = graph.find_or_create_organization("CERN", props={"org_type": "intergovernmental"})
concept = graph.find_or_create_concept("Nuclear Physics")

# find_or_create_entity() still works as a generic fallback for any entity type
entity = graph.find_or_create_entity("Some Entity")
```

### Epistemic Layer

| Method | Description |
|--------|-------------|
| `argue(**kwargs)` | Construct a full argument: claim + evidence + warrant + edges |
| `inquire(**kwargs)` | Add hypothesis, theory, paradigm, anomaly, assumption, or question |
| `structure(**kwargs)` | Add concept, pattern, mechanism, model, analogy, theorem, etc. |

### Intent Layer

| Method | Description |
|--------|-------------|
| `commit(**kwargs)` | Create a goal, project, or milestone |
| `deliberate(**kwargs)` | Open decisions, add options/constraints, resolve decisions |
| `resolve_decision(...)` | Resolve with optional `informs_uid`, `as_of_date`, `session_id`, and `retrieval_trace_id` linkage |

### Action Layer

| Method | Description |
|--------|-------------|
| `procedure(**kwargs)` | Build flows, add steps, affordances, and controls |
| `risk(**kwargs)` | Assess risk or retrieve existing assessments |

### Memory Layer

| Method | Description |
|--------|-------------|
| `session(**kwargs)` | Open a session, record traces, or close a session |
| `journal(label, props?, *, summary?, session_uid?, ...)` | Record a journal entry linked to an optional session |
| `remember(text, *, custom_id?, label?, space_uid?, on_near_duplicate?, async_embed?)` | Cloud can return after text indexing while `searchable.vector_pending` is true. Set `async_embed=False` to wait for the vector. A stable `custom_id` makes retries an upsert |
| `forget(*, uid? \| custom_id?, dry_run?, cascade?, reason?)` | Reversible removal; `dry_run=True` previews the affected edge uids |
| `set_remember_instructions(text, *, space_uid?)` / `get_remember_instructions()` | Per-Space guidance for what agents should remember; surfaced on `remember()` and `retrieve_context()` |
| `distill(**kwargs)` | Create a Summary, Lesson, or governed Skill candidate with source provenance |
| `memory_config(**kwargs)` | Set/get preferences and memory policies |

`output_type="skill"` requires caller-authored SKILL.md content and at
least one provenance field. It always creates a candidate for review:

```python
graph.distill(
    label="Recover a malformed import",
    output_type="skill",
    work_uid="work_import_42",
    props={
        "name": "recover-malformed-import",
        "description": "Use after a spreadsheet import fails schema validation.",
        "content": "# Recovery\n\nValidate headers, normalize dates, then retry.",
    },
)
```

### Agent Layer

| Method | Description |
|--------|-------------|
| `plan(**kwargs)` | Create tasks, plans, plan steps, update status |
| `governance(**kwargs)` | Create policies, set safety budgets, request/resolve approvals |
| `execution(**kwargs)` | Track execution lifecycle and register agents |

### Synthesis (Projects)

Scope a corpus to a `Project` (via `commit(action="project", ...)` then link documents with `PartOfProject`), then mine cross-document signals and generate synthesis articles.

| Method | Description |
|--------|-------------|
| `signals(project_uid, *, signals?, target_types?)` | Mine cross-document structural signals for a project |
| `run_synthesis(project_uid)` | Spawn async synthesis job that turns top clusters into Article nodes; returns `{"job_id": ...}` |

```python
project = graph.commit(action="project", label="Q2 China strategy")
# ...link documents to the project via PartOfProject edges...
signals = graph.signals(project["uid"], signals="clustered_claim_hubs,dialectical_pairs")
job = graph.run_synthesis(project["uid"])
status = graph.get_job(job["job_id"])
```

### Operational Ontology (Layer 7)

Define typed domain objects (Customer, Order, Contract…) as a semantic contract and either **bind them to a SQL database** or extract them from documents — fused onto one object. Connecting a database (credentials/sync) is done in the dashboard; the SDK proposes/reviews schemas, queries, and lists the generated agent read tools.

| Method | Description |
|--------|-------------|
| `propose_ontology_schema(...)` | Draft a schema from a description (+ optional sample docs); returns `{"schema_id", "job_id"}` |
| `activate_ontology_schema(id)` / `get_ontology_schema(id)` / `list_ontology_schemas()` | Schema lifecycle |
| `create_ontology_series_binding` / `sync_ontology_series_binding` / `archive_ontology_series_binding` | Manage SQL-backed dense-measurement bindings |
| `list_ontology_proposals(...)` / `approve_ontology_proposal(id)` / `reject_ontology_proposal(id)` | Review extracted-object proposals |
| `query_ontology(query=..., schema_id=...)` | Typed retrieval with the cognitive overlay fused in |
| `list_ontology_tools()` | The generated read-tool manifest (`search_/get_/summarize_<obj>`) the MCP server renders |

```python
res = graph.propose_ontology_schema(description="Clients, orders, contracts.")
graph.activate_ontology_schema(res["schema_id"])
tools = graph.list_ontology_tools()
ctx = graph.query_ontology(query="Which customers are a churn risk?", schema_id=res["schema_id"])
```

See the [Operational Ontology](https://mindgraph.cloud/docs/ontology) and [Connect a database](https://mindgraph.cloud/docs/connect) docs.

### CRUD

| Method | Description |
|--------|-------------|
| `get_node(uid)` | Get a node by UID |
| `add_node(label, node_type?, props?, agent_id?)` | Add a generic node |
| `update_node(uid, **kwargs)` | Update node fields |
| `delete_node(uid)` | Tombstone a node and all connected edges |
| `add_link(from_uid, to_uid, edge_type, agent_id?)` | Add a typed edge |
| `get_edges(from_uid?, to_uid?)` | Get edges by source or target |

### Search

| Method | Description |
|--------|-------------|
| `search(query, node_type?, layer?, limit?)` | Full-text search |
| `hybrid_search(query, k?, node_types?, layer?, explain?)` | BM25 + vector search with rank fusion; `explain=True` attaches per-leg contributions (`legs`: which legs surfaced each result, the within-leg rank the fusion used, and the leg's raw score) |
| `merge_candidates()` | Pending duplicate pairs recorded by the dedup pipeline, awaiting merge/dismiss |

### Traversal

| Method | Description |
|--------|-------------|
| `reasoning_chain(uid, max_depth=5)` | Follow epistemic edges from a node |
| `neighborhood(uid, max_depth=1)` | Get all nodes within N hops |

### Ingestion & Retrieval

| Method | Description |
|--------|-------------|
| `ingest_chunk(content, *, chunk_type?, ...)` | Ingest a single text chunk (sync): stores, embeds, and runs LLM extraction |
| `ingest_document(content, *, title?, ...)` | Ingest a full document (async): chunks text, returns `job_id`, `document_uid`, `generation_id`, and `attempt_id` |
| `ingest_session(content, *, session_uid?, idempotency_key?, ...)` | Ingest a session transcript (async): links to session, returns `job_id`, `document_uid`, `generation_id`, and `attempt_id`. With `idempotency_key`, a retry returns the first transcript instead of storing a second |
| `get_document_status(document_uid)` | Read authoritative document readiness (`document-status.v1`: `lexical`, `vector`, `extraction`, `attempt_state`, `job_available`) — sync on `MindGraph` and async on `AsyncMindGraph` |
| `wait_for_document(document_uid, *, attempt_id?, until?, timeout_ms?, interval_ms?, cancel_event?)` | Read-only bounded poll (`1 <= timeout_ms <= 300_000`) until `until` (`"lexical"`, `"vector"`, or `"extraction"`) is `"ready"`; pins `attempt_id`, retries `409 status_changed` & `Retry-After`, supports `threading.Event` / `asyncio.Event`, raises typed errors (`DocumentSupersededError`, `ReadinessUnknownError`, `ReadinessNotRequestedError`, `DocumentIncompleteError`, `DocumentWaitTimeoutError`, `DocumentWaitCancelledError`) |
| `resume_document(doc_uid, *, layers?, agent_id?, reprocess?)` | Resume an incomplete document ingestion (`reprocess=True` allows redoing completed passes whose pipeline digest changed) |
| `retrieve_context(query, *, include_forage?, chunk_limit?, known_on?, ...)` | Use `known_on` for a recorded-time read and `include_forage` to control graph foraging. Omit `chunk_limit` to use server defaults on text reads or set it to zero to exclude source passages |
| `get_job(job_id)` | Get in-memory async job status and progress |
| `clear_graph()` | Synchronously clear a standalone graph |
| `start_graph_clear(*, expected_org_id, acknowledge_irreversible)` | Start an irreversible Cloud clear with an owner JWT, the expected organization ID and explicit acknowledgement. Returns a job receipt |
| `get_graph_clear(expected=None)` | Read the latest Cloud clear receipt. Pass the original job to verify both its ID and organization |

#### Waiting for document readiness (`document-status.v1`)

```python
from mindgraph import AsyncMindGraph, MindGraph

# Sync
receipt = graph.ingest_document(content=full_text, title="Q4 Architecture Review")
status = graph.wait_for_document(
    receipt["document_uid"],
    attempt_id=receipt.get("attempt_id"),
    until="extraction",
    timeout_ms=60_000,
)
print(status["readiness"])  # {'lexical': 'ready', 'vector': 'ready', 'extraction': 'ready'}

# Async
async with AsyncMindGraph(base_url, api_key=api_key) as agraph:
    status = await agraph.wait_for_document(receipt["document_uid"], until="vector")
```

### Lifecycle Shortcuts

| Method | Description |
|--------|-------------|
| `tombstone(uid, reason?, agent_id?)` | Soft-delete a node |
| `restore(uid, agent_id?)` | Restore a tombstoned node |

### Cross-cutting

| Method | Description |
|--------|-------------|
| `retrieve(**kwargs)` | Returns an object for `forage` and `curation_counts` and a list for all other actions |
| `forage(query, **options)` | Find evidence across connected topics and inspect the search stop reason |
| `pareto_paths(uid, **options)` | Find paths balancing uncertainty, staleness and hub dilution |
| `atms_support(uid, **options)` | Find minimal sets of assumptions that support a conclusion |
| `detect_cycles(uid, **options)` | Report cycles among related nodes |
| `thematic_highways(uid, **options)` | Find nearby themes in the upper layers of the vector index |
| `navigate(action, **kwargs)` | Search, open, follow and check graph items by handle |
| `traverse(**kwargs)` | Budgeted min-cost traversal; response depth is witness-path hops |
| `evolve(**kwargs)` | Update, correct, retract or restore a node, undo a correction, inspect history, or promote a node into a Space |

### Write readiness and Cloud clear receipts

On direct `remember()` calls, check `bands_evaluated` before interpreting an empty
`near_duplicates` list. A background embedding can skip the semantic check.
The versioned `memory()` API still waits for vector indexing.

A Cloud clear requires `expected_org_id` and `acknowledge_irreversible` set to
`True`. The client checks for receipt support before submitting once.
After an interrupted connection, use `get_graph_clear()` to inspect the latest job.
A failed or interrupted job can have removed data. Check the receipt and graph
state before taking further action. The SDK never retries the clear automatically.

### Health & Stats

| Method | Description |
|--------|-------------|
| `health()` | Health check |
| `stats()` | Graph-wide statistics |

> Account sign-up, login, and API key management live in the [MindGraph dashboard](https://mindgraph.cloud/dashboard) — not the SDK. Get your API key there, then pass it to the `MindGraph` constructor.

## Examples

See [`examples/`](examples/) for runnable demos, including a [research continuity](examples/research_continuity.py) scenario showing cross-session memory retrieval.

## Error Handling

All methods raise `MindGraphError` on HTTP errors:

```python
from mindgraph import MindGraphError

try:
    graph.get_node("nonexistent")
except MindGraphError as e:
    print(e.status, e.body)
```

## License

MIT

### Retry and engine-error contract

HTTP 503 retries are bounded and apply only to reviewed reads (including selected
POST query actions) and keyed `/agent/plan` work operations: `claim_task`,
`heartbeat`, `start_iteration`, `checkpoint_iteration`, `block_task`,
`complete_task`, and `abandon_iteration`. These work operations atomically store
their mutation and idempotency receipt. A nonempty `idempotency_key` must stay
unchanged across attempts. Other writes are not retried automatically; supplying
a key or telemetry request ID on an unsupported route does not change that.

`MindGraphError` preserves the response `status` and `body` and exposes optional
`code` and `retriable` fields. Explicit `retriable: false` always stops retries,
including admission failures and index maintenance. Memory limits, timeouts,
and cancellation remain failures; they do not become empty search results.
Older responses without retry guidance retain retries only for the reviewed
operations above. Each delay, including fallback backoff, is capped at 10 seconds.
Network exceptions and other HTTP statuses are not automatically retried.
