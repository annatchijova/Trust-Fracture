# Trust Fracture — Build Levels

This document names the destination and the coherent levels toward it. It
follows a destination-driven build: each level is a real, usable state of
the final product, not a throwaway prototype and not a phase defined by a
technical concern ("get it working, then add security"). Every level
inherits the invariants the destination needs — epistemic honesty,
determinism/sealing, no LLM in the decision path — from the first level that
needs them, not as a later hardening pass.

Status tracking for each level lives at the top of its section
(`Not started` / `In progress` / `Done`) and must reflect the real state of
the code, not the plan.

## The destination

A CLI-first investigation tool, backed by a graph persisted in Relate
(see `docs/decisions/ADR-001-language-selection.md`), that lets an
investigator determine whether and how an untrusted input in an AI agent
system could gain influence over a privileged operation — and state,
honestly, what the evidence does and does not support.

The destination always distinguishes five epistemic states for any claim it
makes, never collapsing them into a single pass/fail:

- **Structural fact** — verified from configuration, policy, manifests, or
  tool definitions.
- **Structural possibility** — a path the graph shows could exist.
- **Observed behavior** — an event backed by a real execution trace.
- **Verified policy violation** — evidence links source, content,
  behavior, operation, authority, and the specific policy violated.
- **Insufficient evidence** — a valid result, not a failure to conclude.

Graph reachability is never silently treated as proof of exploitability.
The destination supports: path reconstruction between a source and an
operation, authority analysis, trust-boundary detection, control analysis
(what would interrupt a path), and before/after comparison between a
vulnerable and a corrected configuration — each backed by evidence the
system can show its work for, and each capable of answering "insufficient
evidence" instead of guessing.

## Cross-cutting invariants (every level, from the level that first needs them)

- **Epistemic honesty**: no code path may promote a structural possibility
  to observed behavior, or observed behavior to a verified violation,
  without the evidence that distinguishes them. This is load-bearing from
  Level 1, not added when "real" verdicts arrive in Level 3.
- **No float in a sealed value; canonical, type-tagged, versioned
  serialization; SHA-256 sealing with an independent verifier** — reserved
  in the schema from Level 1 even though sealing itself lands in Level 3,
  so no later migration has to retrofit it onto already-persisted data.
- **LLM out of the decision path** — if a language model is used at all, it
  only narrates an already-sealed result; it never produces, promotes, or
  silently influences an epistemic state or a verdict.
- **Real persistence, not a transient copy** — every level operates on data
  actually persisted in Relate and recoverable after the process exits; no
  level builds its own competing in-memory source of truth.

---

## Level 1 — Persisted, epistemically-typed graph core

**Status: Done.** The repository contains typed graph ingestion, persisted Relate storage, and CLI inspection.

Ingest a minimal description of an AI agent system (agents, tools, data
sources, permissions, operations) into Relate as typed nodes and
relationships. Every relationship carries, from this level on, the
metadata fields the whole project needs later: epistemic status (fact vs.
inference), provenance, schema version — even though nothing above this
level consumes them yet.

Standalone usefulness: an investigator can load a system description, close
the process, reopen it, and inspect the persisted graph through the CLI —
with facts and inferences already visibly distinct, not lumped together.

Carries forward: the schema and metadata shape every later level builds on.

## Level 2 — Path and boundary investigation

**Status: Done.** The repository contains bounded path search, boundary analysis, and authority assessment.

Bounded reachability queries between a chosen untrusted source and a chosen
privileged operation. Explicit, formally defined trust boundaries (content
vs. instruction, agent vs. tool, tool vs. protected resource, agent vs.
agent) with a rule for when a path crosses one. Authority analysis that
distinguishes *possessing* a permission from being *authorized to use it in
this context*.

Standalone usefulness: an investigator can ask "is there a path from this
source to this operation" and get an answer that keeps structural
possibility clearly separate from anything stronger — the
reachability-is-not-exploitability invariant is enforced here from day one,
not patched in once verdicts exist.

Carries forward: every path element returned here retains Level 1's
epistemic tagging; nothing here speaks more confidently than its evidence.

## Level 3 — Evidence and verdict layer

**Status: Done.** The repository contains trace-backed epistemic classifications, sealed findings, and an independent verifier.

TraceEvent and Evidence nodes; the full epistemic state machine
(`POTENTIAL_PATH` / `OBSERVED_FLOW` / `VERIFIED_POLICY_VIOLATION` /
`INSUFFICIENT_EVIDENCE`); canonical serialization and SHA-256 sealing of any
finding; a standalone, stdlib-only verifier independent of the code that
produced the seal.

Standalone usefulness: an investigator gets a structured, sealed finding —
not a raw query result — with its epistemic state, its supporting evidence,
and its limitations stated in the same object.

Carries forward: the metadata reserved in Level 1 is now actually populated
and sealed; no retrofit onto existing data was needed.

## Level 4 — Scenario corpus

**Status: Done.** The six negative controls run with
`python -m pytest -q tests/test_negative_controls.py`. Three synthetic scenario
pairs also run through the CLI, sealed-finding path, and independent verifier
in `tests/test_investigation_scenarios.py`. Vulnerable variants report
`POTENTIAL_PATH`; protected variants report `INSUFFICIENT_EVIDENCE` because
the fixture contains no route. Neither result establishes real-world control
effectiveness; the blocked negative control records only a synthetic denial.
See the [scenario corpus](SCENARIO_CORPUS.md) for the model and its limits.

The three investigation scenarios (tool-output injection, retrieved-document
injection, confused deputy), each with a vulnerable and a protected variant,
plus the mandatory negative controls: benign external content, an
instruction quoted as data rather than executed, an authorized operation, a
structural path with no observed execution, a case with genuinely
insufficient evidence, and an operation blocked by a valid control.

Standalone usefulness: a full, reproducible corpus an investigator can run
the Level 2/3 engine against, immediately showing that the system does not
label every case as a violation.

Carries forward: built entirely on Levels 1-3's real machinery — no mocked
graph, no scripted verdicts.

## Level 5 — Control analysis and before/after comparison

**Status: Done.** Explicit Control bindings name candidate relationship cuts.
The read-only `analyze-controls` command reports their bounded path coverage;
`compare-configurations` queries separate persisted snapshots and seals the
before/after investigations and their structural differences. Both report
`WARN / structural_model_only`, never runtime control effectiveness.
See [control analysis](CONTROL_ANALYSIS.md) and [ADR-002](decisions/ADR-002-structural-control-comparison.md).

Control nodes and the analysis of which controls interrupt which paths;
dominator- or cut-based analysis where the investigation actually calls for
it (never added merely to be mentioned). The vulnerable-to-corrected
comparison: which paths disappear, which persist, and an independent
re-verification step — a path disappearing from the graph is never by
itself treated as proof the underlying issue is fixed.

Standalone usefulness: an investigator can take a vulnerable configuration,
apply a candidate control, and get an honest comparison of what changed and
what the comparison does and does not prove.

Carries forward: uses Level 3's sealed evidence format for both the "before"
and "after" states, so the comparison itself is auditable.

## Level 6 — CLI ergonomics and export polish (stretch)

**Status: Done.** The repository has a read-only `render-report` command
that turns a verified sealed JSON artifact into a self-contained HTML report
with a compact SVG path view. The sealed JSON remains the source of truth; the
HTML is presentation only. See [readable reports](REPORTING.md). The query
cookbook for direct Cypher investigation is documented in
[QUERY_COOKBOOK.md](QUERY_COOKBOOK.md).

Additional visualization beyond the current compact path view is deliberately
deferred until a concrete investigative task shows that the static reports
are insufficient — this is a recorded decision, not open work.

This was explicitly the first level dropped if time ran out. It was reached;
every invariant above is inherited and verified (see
[LEVEL6_VALIDATION.md](LEVEL6_VALIDATION.md)).

## Level 7 — Local read-only web viewer

**Status: Done.** `trust-fracture serve` starts a local, read-only HTML
viewer (`src/trust_fracture/web.py`): an index of node counts, a bounded
path investigation page, an authority assessment page, and a
seal-and-view page that renders a sealed `investigation_snapshot` through
the exact same `report.render_report` function `render-report` uses — one
presentation path for sealed data, not two. No write endpoint exists.

This level explicitly reopens the deferral recorded in
`docs/ARCHITECTURE.md`'s "What this architecture defers", `docs/REPORTING.md`,
and `docs/QUERY_COOKBOOK.md` — by the author's explicit, informed decision,
not a silent reversal of Level 6's "Done" status above. See
[ADR-003](decisions/ADR-003-local-read-only-web-viewer.md) for the forces,
the decision, and what this level still does not do.

Standalone usefulness: an investigator can browse bounded-path
investigations, authority assessments, and sealed findings interactively,
without a CLI round-trip and a browser refresh per question.

Carries forward: every route calls Level 2-6's existing read-only query,
authority, and evidence functions — no new decision logic was written to
support this, only a new delivery mechanism for results those layers
already produce. Binds to loopback by default; the operator must pass
`--allow-non-loopback` explicitly to bind elsewhere, and that still adds no
authentication of its own.

Explicitly out of scope for this level: `analyze-controls` and
`compare-configurations` have no web route. A concrete need for either is
a future, separate addition — see ADR-003's revisit trigger.

## Level 8 — Real trace evidence (first cut)

**Status: Done**, scoped narrowly. `trust-fracture ingest-otel` reads a
real OTLP/JSON trace export and records a TraceEvent for every
`gen_ai.execute_tool` span (OpenTelemetry's GenAI semantic conventions,
status: Development) whose `gen_ai.tool.name` and `gen_ai.agent.name`
match an existing Tool and Agent node's own `name` property, exactly and
case-sensitively. A match binds the observation to the structural
`INVOKES` edge between them when exactly one exists. Every span the
engine cannot act on is reported with a reason — unmatched tool, unmatched
agent, a tool-only span with no agent to correlate against, or a trace
already recorded — never silently dropped and never used to guess or
create a graph node from trace data alone.

This closes the gap Levels 1-7 left: until now, the only way to promote a
path past `POTENTIAL_PATH` was to type an `observe` command by hand for
every edge, for every run. `ingest-otel` and `observe` write through the
exact same mechanism (`GraphStore.record_observation`) — there is still
only one way evidence enters the graph, just two ways to reach it.

Standalone usefulness: an investigator who already has a structural
scenario loaded (Level 1) and a real trace capturing some of its agents
actually calling some of its tools can ingest that trace directly, without
hand-typing `observe` once per edge, and get back a plain report of what
did and did not become evidence.

Carries forward: no change to the epistemic model, the sealed-finding
format, or any promotion rule — `ingest-otel` is a second producer for
`record_observation`'s existing contract, not a new one.

**What this does not do, by design, not yet reached:**

- Ingest any GenAI operation other than `execute_tool` — no `chat`,
  `invoke_agent`, or retrieval spans become ContentArtifact/Instruction
  evidence yet.
- Correlate by anything other than an exact, case-sensitive name match —
  no fuzzy matching, no span-attribute-to-node-id mapping convention, and
  no handling for two nodes sharing one name (reported as ambiguous, not
  guessed).
- Read the OTLP protobuf/gRPC wire format — JSON export only.
- Capture a live trace itself — `ingest-otel` reads a file already
  exported by the instrumented system; this project does not run a
  collector.

A concrete need for any of these is a future, separate addition, the same
way Level 7 recorded its own deferrals rather than silently expanding scope.

---

## Validation cadence

Each new level gets an adversarial review against its own correctness and
against whether it preserved the invariants of the levels before it, as it
is built — not a full regression pass after every level. An integrated
adversarial review and an integrated test run happen once the levels
actually attempted are reached, confirming the construction rather than
discovering for the first time whether the pieces fit.
