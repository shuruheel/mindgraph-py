# Changelog

## Unreleased

### Changed

- `batch()` names its parameters `nodes`, `edges` and `agent_id`, and documents `weight`, `confidence` and `props` on links. Earlier servers ignored the weight and confidence of a batch link, and stored 0.5 and 1.
- The matching server also answers 400 to a batch field it does not know, such as `valid_from` or `space_uid`, which earlier servers ignored.

## 0.22.0 (2026-12-12)

Search connected evidence with `forage("release criteria")` and inspect the returned items and stop reason. Four traversal helpers explain how evidence connects. Direct Cloud writes can return while the vector is pending. Set `async_embed=False` on `remember()` when the next operation needs vector search.

### Added

- `pareto_paths()`, `atms_support()`, `detect_cycles()` and `thematic_highways()` expose read-only graph analyses. `include_forage` controls the additional search in context retrieval.
- `start_graph_clear()` and `get_graph_clear()` start and inspect owner-confirmed Cloud clears. The client checks for job support first and sends the write once.
- New types describe exhibits, depictions, callouts and causal links.
- Both `MindGraph` and `AsyncMindGraph` expose the new traversal and Cloud clear methods. The wheel includes a `py.typed` marker for type checkers.

### Changed

- Direct `remember()` responses can report `searchable.vector_pending` and `bands_evaluated`. When the semantic check is skipped, an empty `near_duplicates` list cannot rule out semantic duplicates. The `memory()` facade still waits for indexing.
- Forget receipts can include `aliases_kept`. The error codes `already_forgotten` (404) and `merged` (409) distinguish two reasons a memory cannot be forgotten.

### Fixed

- Standalone `clear_graph()` now sends an empty JSON object so servers that validate JSON can read the request. This is a destructive operation. Cloud still requires a separate explicit confirmation.

### API and compatibility

- `retrieve(**kwargs)` now declares dictionary results for `forage` and `curation_counts`. Other actions still return lists. Code using a dynamic action should check the result before iterating.
- `clear_graph()` keeps its standalone behavior. Cloud background clears require an owner JWT and explicit confirmation. A failed job can include partial removal counts. Inspect the receipt after a lost response before making another decision.

## 0.21.0 (2026-11-24)

Adds `navigate()` for `POST /navigate` on both `MindGraph` and `AsyncMindGraph`: an agent reads the graph by handles, one move at a time (recursive navigation, batch A4). Needs a server with `/navigate` (mindgraph-rs #266, #271, #273); older servers answer 404.

### Added

- **`navigate(action, **args)` (`#27`).** Keyword arguments for every move
  argument (`query`, `source`, `node_types`, `handles`, `relations`,
  `direction`, `depth`, `window`, `rounds`, `range`, `name`, `token`, `text`,
  `focus`, `pin`, `drop`, `valid_at`, `budget_tokens`, `limit`,
  `project_uid`); unset ones are not sent. The moves `search`, `open`,
  `around`, `follow`, `walk`, `lookup`, `more` and `check` return the listing
  result (`move`, `state`, `items`, `next`, a `token` for `more`, and the
  rendered `text`); `context` returns the `/retrieve/context` response with
  its `working_set` block. `check` items carry `support` (verdict and surviving
  chains) and `head` (where the replacement chain ends); listing items may
  carry `linked`. Every move is a read, so `/navigate` joins the read POSTs
  that retry on 503, in step with the TypeScript SDK.

## 0.20.0 (2026-11-22)

Adds **EA7 Use 2** weighted epistemic support chains and alternative-proof survival (`POST /traverse` `action: "epistemic_support"`) on both `MindGraph` and `AsyncMindGraph`, plus read-only retry classification.

### Added

- **Epistemic support chains & survival status (`EA7` Use 2, `#25`).** Added
  `"epistemic_support"` to read-only `READ_ACTIONS["/traverse"]` (in sync with
  `mindgraph` TS SDK) and added `epistemic_support(uid, *, k=3, max_hops=6)` on
  both `MindGraph` and `AsyncMindGraph`, returning `survival_status`
  (`supported`, `unbacked`, `partially_invalidated`, `unsupported_invalidated`),
  `has_broken_dependency`, `score_semantics`
  (`ranking_triage_not_bayesian_posterior`), and ranked multi-hop `chains`.

## 0.19.0 (2026-11-22)

Adds sync (`MindGraph`) and async (`AsyncMindGraph`) Document Readiness Lifecycle (`document-status.v1`) inspection and bounded wait helpers (`get_document_status`, `wait_for_document`), typed readiness errors, Python 3.9-compatible TypedDict shapes, and `resume_document` `reprocess` support.

### Added

- **Document Readiness Lifecycle (`document-status.v1`, RL4 & RL5).** Added sync
  (`MindGraph`) and async (`AsyncMindGraph`) `get_document_status(document_uid)`
  and `wait_for_document(document_uid, ...)` helpers with attempt pinning,
  `attempt_state`-only active/terminal classification, transparent
  `409 status_changed` retry, RFC 9110 `Retry-After` clamping to deadline,
  immediate `ValidationError` bounds checks (`1 <= timeout_ms <= 300_000`),
  `threading.Event` / `asyncio.Event` cancellation, typed errors
  (`ValidationError`, `ReadinessUnknownError`, `DocumentSupersededError`,
  `ReadinessNotRequestedError`, `DocumentIncompleteError`,
  `DocumentWaitTimeoutError`, `DocumentWaitCancelledError`), TypedDict shapes
  (`DocumentStatus`, `DocumentStatusReadiness`, `DocumentStatusError`),
  optional `reprocess` on `resume_document`, and README contract examples.

## 0.18.0

### Memory API v1

- Keep response and request annotations evaluable on the supported Python 3.9 minimum.

- Add typed immutable Space-bound clients for remember, context, forget, list, and profile, capability discovery, scoped response validation, and read-only retry classification. Requires a server advertising `memory.v1`; unsupported servers fail explicitly without legacy fallback. Existing APIs remain available.


### Added

- **`known_on` on `retrieve_context`.** A UTC date or date-time: the read answers
  from what had been recorded by that moment, of what is still kept. The
  response carries a `known_on` block (the echoed date, `changed_since`,
  `expansion`, `pool_short`). Needs a server with the read enabled. A server
  that predates the field ignores it, so the client raises `MindGraphError`
  with code `known_on_ignored` when the echo is missing instead of returning
  today's answer under a past date.
- **`idempotency_key` on `ingest_session`.** A request whose key already
  produced a transcript returns that Document with `deduplicated: True` and an
  empty `job_id`, so a retry after a timeout does not store the transcript
  twice. Needs a server with mindgraph-rs#145; an older server ignores the key.
  The client still never retries this call on its own.

## 0.17.0 (2026-11-10)

`retrieve_context` catches up with the server: point-in-time recall, a
token-budgeted text rendering, and the rerank and intent options. Everything
here is additive. The new parameters need MindGraph Cloud or `mindgraph-server`
1.14 or later; an older server ignores fields it does not know.

### Added

- **Point-in-time recall on `retrieve_context`.** `as_of` answers with what had
  been stated by a date; `occurred_from` / `occurred_to` restrict results to an
  occurrence window. The response carries a `time_filter` block with the echoed
  filter and what it excluded.
- **Text rendering with a token budget.** `format="text"` adds `context_text`,
  `used_tokens`, `truncated` and `omitted` to the response, bounded by
  `max_tokens` (minimum 256, default 8000). `sort="chronological"` orders
  `graph.nodes` by date, and `retrieval_mode="exhaustive"` widens retrieval
  for list and count questions.
- **Rerank and intent.** `rerank=True` applies the question-aware rerank to
  graph-expansion candidates. `intent` (up to 2,000 characters) tells the
  reranker what the caller is doing; it is never used as a search term and
  never stored.
- **More `retrieve_context` parameters:** `explain` (per-leg contributions on
  direct nodes, unscoped callers only), `include_ledger`, `article_char_limit`,
  `article_min_similarity` and `ontology` (`{"mode": ..., "schema_id": ...}`).

### Changed

- **`as_of` means statement time.** On server 1.14+ a node is admitted when one
  of its source documents was stated on or before the date; its own fact dates
  no longer exclude it. Use `occurred_from` / `occurred_to` for a fact-time
  window. `time_filter["axis"]` says which applied.

## 0.16.0 (2026-10-02)

The small-text memory fast path and a reviewed retry policy. Requires MindGraph
Cloud or `mindgraph-server` 1.14.0 for the new `/memory/remember` and
`/memory/forget` routes; every other method is unchanged.

### Added

- `remember(text, *, custom_id=None, label=None, props=None, confidence=None,
  salience=None, agent_id=None, space_uid=None, on_near_duplicate=None)` →
  `POST /memory/remember`: a synchronous write that is BM25- and
  vector-searchable when it returns (`searchable["bm25"]` / `["vector"]` report
  readiness honestly). A stable `custom_id` makes re-sends an upsert of the same
  node (`action` of `"updated"` or `"unchanged"`) instead of a duplicate; without
  one, an exact duplicate is reused unless `on_near_duplicate="create"`.
- `forget(*, uid=None, custom_id=None, dry_run=False, cascade=None, reason=None,
  agent_id=None)` → `POST /memory/forget`: reversible removal (tombstone plus
  connected edges); `dry_run=True` previews the affected `edge_uids`, and the
  response names the undo path (`restore` + `restore_edge`). Raises `ValueError`
  when neither target is given.
- `set_remember_instructions(text, *, space_uid=None, agent_id=None)` /
  `get_remember_instructions(*, space_uid=None)` on `/memory/config`: per-Space
  operator guidance returned on every `remember()` response and at the top level
  of `retrieve_context()`.

### Changed

- Retries follow the server's guidance (`mindgraph/_retry.py`). A 503 is
  retried only for reviewed read requests and the keyed work operations
  (`claim_task`, `heartbeat`, `start_iteration`, `checkpoint_iteration`,
  `block_task`, `complete_task`, `abandon_iteration`), never for other writes;
  an explicit `retriable: false` in the error body always stops retries.
  `MindGraphError` exposes the server's `code` and `retriable` fields. The policy
  is kept in step with the TypeScript SDK.

### Fixed

- Annotations in the retry module stay compatible with Python 3.9.

## 0.15.1 (2026-08-19)

Patch release for the authored ontology-object contract used by the investment
deal-flow workflow. These methods require the corresponding MindGraph Cloud
ontology mutation and weighted-scorecard endpoints; existing methods remain
backward compatible.

### Added

- `update_domain_object(...)` for schema-validated authored updates with
  optimistic concurrency, explicit unset semantics, and an audit reason.
- `query_domain_structured(...)`, including deterministic
  `weighted_scorecard` aggregates.
- Schema-bound and path-safe domain-object/context reads for generated deal-flow
  tools.

## 0.15.0 (2026-08-17)

Python parity for MindGraph Cloud's dense time-series and governed
skill-capture surfaces. The new methods require a server that implements
`/reality/series`, ontology Series bindings, and `output_type="skill"`
on `/memory/distill`; existing methods remain backward compatible.

### Added

- **Time-series methods** for create, append, bounded keyset windows,
  aggregation, latest values, entity discovery, batch latest/aggregate, and
  deletion.
- **Ontology Series bindings** with typed backing metadata plus create, sync,
  inspect, and archive methods for SQL-backed measurements.
- **Governed skill distillation** through the exported
  `SkillDistillProps` type and overloads that distinguish skill candidates
  from Summary/Lesson requests. Skill distillation creates a review candidate;
  it never publishes directly.

### Changed

- 503 retries honor a positive `Retry-After` delta-seconds header (capped at
  10 s), falling back to the existing exponential backoff when absent. Client
  prerequisite for MindGraph Cloud's tenant-pool admission control — this
  change must be published before that server feature deploys.

## 0.14.0 (2026-07-29)

Python parity with the TS SDK 0.14.0 coding-agent work surface. Same
compatibility note: the work composites and identity actions require a server
newer than mindgraph 1.10.0 (local build of `mindgraph-server` from main until
the next cloud deploy).

### Added

- Durable-work composites forwarded through `plan(**kwargs)` (`resume_work`,
  `claim_task`, `heartbeat`, `start_iteration`, `checkpoint_iteration`,
  `block_task`, `complete_task`, `abandon_iteration` with fencing fields).
- External identity on `entity(**kwargs)` (`identity`, `identity_space_uid`,
  `resolve_identity`).
- `memory_sync(**kwargs)` for the memory-file sync surface.

## 0.13.0 (2026-07-23)

### Added

- **Project scope on corpus calls.** `search()`, `hybrid_search()`,
  `ingest_document()`, and `retrieve_context()` accept a `project_uid` keyword,
  confining the call to one project's admitted sources (server >= 1.10.0).
  `project_uid` is **keyword-only** on every one of them, so existing positional
  calls such as `search("q", "Claim")` keep binding `"Claim"` to `node_type`.

### Note

- The structured ontology query surface added to the TypeScript SDK in 0.13.0
  (`/ontology/query/structured`, schema manifests, generated tool descriptors) is
  not yet exposed here. Untyped access via the existing request helpers continues
  to work.

## 0.12.0 (2026-07-18)

### Added

- `retrieve_context()` gains `graph_expansion_limit`, `graph_max_depth`, and
  `valid_at` keyword arguments.

### Changed

- `resolve_decision()` against server >= 1.9 is replace-semantics: re-resolving
  tombstones the prior `DecidedOn` edge (exactly one live canonical edge) and
  the response reports `replaced_decided_on`; invalid decision/option/context
  UIDs are rejected up front. Merge-candidate rows carry per-side
  `node_a_truth_status`/`node_b_truth_status`. The offline contract suite now
  asserts the resolve/distill wire names, so a rename goes red in CI.

- `traverse()` documents the server 1.9 min-cost witness semantics: `depth`,
  `parent_uid`, `path_cost`, and `path_confidence` refer to the selected
  cheapest path rather than first-discovery BFS.

## 0.11.0 (2026-07-07)

### Added

- `create_domain_object(schema_id=, object_type=, canonical_name=, **kwargs)`
  → `POST /v1/ontology/objects` (auto-approved manual object create).
- `ontology_stats(schema_id, sample=None)` → `GET /ontology/stats`
  (per-type field fill rates + `near_empty` flags + identity collisions).
- Ingest kwargs: `ontology_schema_id` on document/session/chunk, and
  `participants` / `occurred_at` / `context` on document/session (feed
  transcript participant-attribution; server >= mindgraph 1.8.0).
- Server 1.8.0 fields flow through the untyped dict responses without code
  changes: `source_documents` gain `ingested_by_name`/`occurred_at`, and
  `/retrieve` accepts `include_sources`.

## 0.10.0 (2026-07-04)

### Added

- `export_provenance(document_uid)` - document-scoped PROV-O / CiTO /
  W3C Web Annotation JSON-LD (`GET /export/prov`; server >= mindgraph 1.7.0).
- `schema_fill_stats(sample=..., layer=...)` - per-type live counts +
  sampled per-field fill rates (`GET /stats/schema-fill`).
- Server 1.7.0 fields flow through the untyped dict responses without code
  changes: Claim `valid_from`/`valid_until`/`polarity`/`modality`/
  `quantification`/`subject`/`predicate`/`object`/`canonical_key`, retrieve
  annotations `currently_valid`/`valid_at_time` (request field `valid_at`),
  and the `top_k_paths` traverse action (`k`/`max_hops`/`max_cost`).


## 0.9.1 (2026-07-04)

### Docs

- `traverse()` docstring documents the `path_cost` / `path_confidence` fields on
  traversal steps (server ≥ mindgraph 1.6.0); responses are untyped dicts, so the
  fields flow through without a code change.

## 0.9.0 (2026-06-29)

### Added

- `ingest_document()` gains optional `page_offsets`, `page_count`, `mime_type`, and
  `force_reingest`. `page_offsets` entries are `{"page", "char_start"}` where
  `char_start` is a UTF-8 **byte** offset into `content`. Identical content reuses the
  existing Document (response `deduplicated`). Server ≥ 1.5.0.
- `retrieve_context()` responses: Claim/graph nodes may carry `source_chunks`
  (citation provenance: chunk offsets, page range, matched quote, anchor selector)
  and `believed_by` (per-agent assertion stance: `agent_uid`, `agent_label`,
  `confidence`). Documented in the method docstring.
- `backfill_anchors()` — start the `/backfill/anchors` job (populate
  `ExtractedFrom.location` selectors for pre-existing edges).

## 0.8.0 (2026-06-17)

### Added

- `list_ontology_tools()` — the generated read-tool manifest
  (`GET /v1/ontology/tools`): per active object type, descriptors for
  `search_<objs>` / `get_<obj>` / `summarize_<obj>` that an MCP server (or your
  own agent loop) renders into tools. `summarize_<obj>` returns the object —
  whether mapped from a connected SQL database or extracted from documents —
  plus its cognitive context. Parity with the TypeScript SDK.
- `backing` kwarg on ontology object-type creation — bind a type to an external
  SQL source (Layer 7 semantic contract). Connection management itself stays in
  the dashboard.

## 0.7.0 (2026-06-14)

### Added

- `preferences(query=None, k=10, limit=None, offset=None)` — retrieve the
  user's stated/learned preferences (server ≥ 1.4.0). With a *query*,
  topic-relevant preferences via the semantic leg; without one, all
  preferences by salience. Returns a list of search results
  (`{"node": ..., "score": ...}`). For advice/recommendation requests.

(Changelog note: 0.5.0–0.6.0 were published without changelog entries; this
file resumes at 0.7.0.)

## 0.4.1 (2026-04-16)

### Docs

- README: correct `add_claim` / `add_evidence` / `add_observation` signatures and `find_or_create_entity` parameter name to match `mindgraph/client.py`.
- README: remove Management (Cloud only) section — those methods were never part of the SDK. Account sign-up, login, and API key management live in the [MindGraph dashboard](https://mindgraph.cloud/dashboard).

No code changes in this release.

## 0.4.0 (2026-04-16)

### Synthesis (Projects)

Scoped-corpus synthesis: mine cross-document signals for a `Project` and turn top idea clusters into Article nodes via a background job.

- `signals(project_uid, *, signals=None, target_types=None)` — `GET /synthesis/signals/{project_uid}`. Returns entity bridges, claim hubs, ranked/clustered claim hubs, theory support gaps, concept clusters, analogy candidates, and dialectical pairs.
- `run_synthesis(project_uid)` — `POST /synthesis/run/{project_uid}`. Spawns a background synthesis job and returns `{"job_id": ...}`; poll with `get_job()`.

## 0.2.0 (2026-03-30)

### New Entity Types

The Reality layer now has first-class node types instead of a single generic `Entity`:

- **Person** — Named individuals (`find_or_create_person`)
- **Organization** — Companies, nonprofits, government bodies (`find_or_create_organization`)
- **Nation** — Countries and sovereign states (`find_or_create_nation`)
- **Event** — Named occurrences (`find_or_create_event`)
- **Place** — Geographic locations (`find_or_create_place`)
- **Concept** — Topics, subjects, defined terms (`find_or_create_concept`)
- **Entity** — Retained as fallback for technology, product, and other types

### New Convenience Methods

- `find_or_create_person(label, props?, agent_id?)`
- `find_or_create_organization(label, props?, agent_id?)`
- `find_or_create_nation(label, props?, agent_id?)`
- `find_or_create_event(label, props?, agent_id?)`
- `find_or_create_place(label, props?, agent_id?)`
- `find_or_create_concept(label, props?, agent_id?)`
- `add_claim(label, content, confidence?, agent_id?)`
- `add_evidence(label, description, agent_id?)`
- `add_observation(label, description, agent_id?)`

### New Edge Types (18)

**Structural:** MEMBER_OF, LEADER_OF, FOUNDED_BY, BASED_IN, CITIZEN_OF, LOCATED_IN, OCCURRED_AT, PARTICIPATED_IN

**Stance:** ALLIED_WITH, RIVAL_OF, REPORTS_TO, ENDORSES, CRITICIZES

**Concept/Influence:** RELATED_TO, EXPERT_IN, OPERATES_IN, STRENGTHENS, CHALLENGES

### Breaking Changes

- `find_or_create_entity` with `entity_type="person"` now returns `node_type: "Person"` instead of `"Entity"`. Code that filters on `node_type == "Entity"` for people/organizations should update.
- `find_or_create_entity` still works and is backward-compatible — it routes to the correct type internally.

## 0.1.5 and earlier

Initial release with core CRUD, cognitive endpoints, entity resolution, decision management, and journal support.
