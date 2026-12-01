# ADR-002 — Compare explicit structural control cuts against persisted snapshots

Date: 2026-12-01
Status: accepted after independent design and implementation review
Reversibility: one-way-ish; published analysis artifacts need a versioned reader
if their interpretation changes.

## Forces at the time

The persisted graph already supports bounded undirected propagation paths,
Control nodes, arbitrary scalar node properties, and sealed findings. Level 4
contains disconnected synthetic protected variants, but no explicit statement
of which relationship a control intends to interrupt. Removing a path from a
model cannot establish that a real control works.

The investigator controls both local databases, node properties, and CLI IDs.
They can supply missing, duplicate, mistyped, or misleading references. The
engine must reject invalid selections and must not interpret control prose as
instructions or evidence of enforcement. Direct database corruption and a
concurrent writer are outside the supported single-writer investigation model.

## Decision

A selected Control node may declare one scalar `interrupts_relationship_id`.
It names exactly one existing propagation relationship in the before graph.
The binding is a modeled intervention, never an observed block. Several controls
can be selected together; their referenced edges form the candidate cut. Existing
Control nodes without this property remain loadable but cannot be analyzed as
an explicit intervention. The graph schema stays at version 1: the property is
an opt-in use of its existing extensible scalar property map. Reports separately
carry `analysis_schema_version: "1"` and a fixed rule version.

Analyze all paths within the requested hop bound. Partition them by whether they
use a selected relationship. A selected control on no route has zero coverage;
a graph with no baseline route has no demonstrated cut. No graph is mutated.

Compare independently queried before and after databases with stable entity and
relationship IDs and matching investigation endpoint types. Report removed,
persisting, and added paths using topology descriptors, not enumeration order.
Compare actual after routes to the predicted survivors. Preserve the edge type,
ID, walk endpoints, epistemic status, and provenance in sealed path evidence.
Metadata changes are recorded separately from topology identity.

A comparison seals the before and after investigation snapshots separately,
checks their digests, and includes them in a sealed comparison. Snapshots contain
all bounded paths as well as the existing strongest Finding. Timestamps remain
outside hashed payloads. The existing independent stdlib verifier can verify the
outer artifact and either extracted snapshot; its digest-only contract is unchanged.

Reject missing or ambiguous endpoints and controls, unsupported node types,
non-propagation or missing binding references, duplicate control selections,
and invalid bounds. Limit a selection to 100 controls and a query to 1,000 paths;
request one extra row and fail on overflow, never silently truncate. This bounds
returned data, not Relate's internal query time. The existing 20-hop ceiling still
applies. An overflow is an error and cannot produce a protected-looking report.

Use `WARN` with `guarantee_level: "structural_model_only"` for valid reports.
A matching prediction is not PASS for real-world control effectiveness.
Output is atomic and cannot overwrite either evidence database through a direct
path, symbolic link, or hard link. No LLM participates in analysis or sealing.

## Alternatives rejected

- **Infer effectiveness from a missing route** — trivial to compute, but missing
  entities or omitted relationships can create the same observation.
- **Encode controls as prose or match on descriptions** — flexible but makes
  interpretation depend on narrative rather than explicit identifiers.
- **Reify every relationship as another graph node** — permits graph-native
  control-to-edge links, but changes the existing persisted graph shape and
  expands the migration surface for a requirement currently served by scalar IDs.
- **Implement general minimum-cut or dominator algorithms now** — stronger for
  discovering optimal placements, but the current need is evaluating explicitly
  selected interventions. Enumerated bounded paths already answer that question.
- **Apply controls by deleting evidence** — produces an after graph conveniently,
  but destroys the distinction between a prediction and an independently supplied
  configuration. Investigations remain read-only.

## Assumption this rests on

IDs identify the same modeled entities in both snapshots; callers do not rename
entities between them. The finite graph and bounded path set are useful for the
local synthetic investigations. A declared interruption is a proposal, not proof
of runtime enforcement or of completeness of either system description.

## Consequences and revisit trigger

Accepted: each Control binds one relationship; compound interventions use multiple
Control nodes. Queries may refuse large path sets. Comparing reachability does not
evaluate policy predicates, runtime enforcement, or missing evidence.

Revisit when a real investigation needs one control to bind several relationships,
a trace-backed enforcement claim, renamed-entity alignment, optimal cut discovery,
or when path enumeration exceeds the stated budget. Such changes require a new
analysis rule/schema version; do not silently reinterpret old reports.

## Anchored at

`src/trust_fracture/controls.py`, the graph-store record lookup and bounded-path
APIs, and the `analyze-controls` / `compare-configurations` CLI commands.
