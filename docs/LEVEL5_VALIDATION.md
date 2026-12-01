# Level 5 Validation

Date: 2026-12-01
Base: `e996b66`
Restore tag: `freeze-level4-validated-20261201-182852` (published to origin)

## Objective and scope

Evaluate explicit candidate controls against persisted bounded propagation paths
and compare their prediction with a separately supplied configuration. Preserve
Levels 1–4's epistemic classifications, read-only investigation, canonical seals,
and independent verification. No runtime control effectiveness is claimed.

The implementation adds `analyze-controls` and `compare-configurations`, with a
separate two-route synthetic before/after fixture. Controls name one existing
relationship through `interrupts_relationship_id`; selected bindings form a
hypothetical edge cut. All valid reports carry `WARN / structural_model_only`.

## Reasoning and independent review

Observation: Level 4's protected fixtures omit an input-reading edge but cannot
identify which control would interrupt a particular persisted route.

Hypothesis: explicit identifier bindings allow deterministic bounded cut coverage,
while independent after queries expose bypasses and unexpected changes.
Prediction: a single branch control leaves one route; a joint cut removes both;
comparing an unchanged graph cannot agree with that proposed joint removal.
These predictions were confirmed by the real Relate and CLI tests.

Refuting alternative: a disconnected input or an omitted entity could look like
successful protection. Level 5 requires existing, uniquely identified endpoints,
typed actors and operations, and valid explicit bindings. It reports topology
changes and prediction agreement, never that a control caused the changes.

A separate reviewer inspected the proposed design before implementation and the
live implementation afterwards. The reviewer required explicit binding validation,
a distinct Level 5 fixture, canonical path ordering/deduplication, timestamp-free
nested payloads, stable IDs, and no inference of effectiveness or causality.
The final integrated review approved the transition across Levels 1–5.

One diagnostic finding was verified against the live code: a missing selected
Control failed safely but its error did not identify the control context. The
error is now contextualized and covered by the CLI tests. A malformed test setup
for duplicate relationship IDs initially omitted mandatory edge metadata, causing
an earlier parser error; the setup was corrected to isolate ID ambiguity, and the
uniqueness assertion then passed without weakening it.

Existing files were edited with unique anchors, reviewed dry runs, backups under
`/tmp`, and post-write checks (Python AST parsing for source). New modules and
fixtures were written directly. Existing graph schema and canonicalization
versions remain 1; the new reports have their own analysis schema/rule versions.

## Verification results

- Final complete suite: **133 passed in 8.00 seconds**, no skips.
- `python -m mypy src`: success for all 14 source modules.
- Scenario, negative-control, existing finding, evidence, and verifier tests
  remain in the complete run.
- Actual path ceiling: 1,000 one-hop parallel routes produce a complete report;
  route 1,001 raises `GraphStoreError` instead of returning a partial result.
- Control ceiling: 100 selections succeed and 101 fail.
- Real CLI workflow from `CONTROL_ANALYSIS.md`: the single cut reports 2 baseline,
  1 interrupted, and 1 remaining path. The joint comparison reports 2 removed
  paths, 0 added paths, and a matching model prediction.
- The documented analysis, comparison, and extracted before/after envelopes all
  passed the independent stdlib verifier. Altering a comparison payload without
  changing its digest is rejected.
- Fresh CLI processes with `PYTHONHASHSEED=1` and `2` and reversed input node/edge
  insertion order produced identical outer and nested digests. Each of the six
  resulting envelopes was independently verified.
- Alias tests protect either evidence database through direct paths, symbolic
  links, and hard links. Read-only analysis preserves database bytes. A failed
  report write returns the valid seal on stdout and an error exit status.

## Test falsifiability

Before implementation, the new integration tests failed because the controls
module did not exist. Two additional in-memory mutations, confined to separate
processes and never written to repository files, demonstrated the semantic oracles:

1. Ignoring selected cut edges fails the expected interrupted-path count (0 vs 1).
2. Reusing the before result instead of querying after fails prediction agreement.

Tests also distinguish partial cuts, shared-edge cuts, zero baseline paths,
unrelated controls, added routes, metadata-only changes, missing/wrong-type
entities, ambiguous IDs, invalid references, duplicate selections, bad bounds,
output aliases, and recoverable persistence errors. These are scoped experiments,
not an exhaustive mutation or resource audit.

## Observed limitation: returned-path budget is not a query-time budget

An additional experiment put 998 parallel input edges into a four-hop fixture.
Relate's traversal did not finish promptly; that experiment and the first full
run containing it were interrupted. Neither produced a successful partial report.
The boundary test was then isolated to a one-hop graph, preserving the actual
1,000/1,001 acceptance/rejection oracle without conflating it with planner cost.
The final full run completed after this test setup correction.

This is an observed availability limitation, not a performance guarantee. The
SDK exposes no query-timeout argument on `connect`; the feature bounds returned
rows and hop depth, not internal search time. Dense/multigraph investigations
require a smaller hop bound or an external process time budget. Small local
synthetic graphs remain the supported scope. Revisit before supporting large or
untrusted dense graphs; do not interpret the row ceiling as protection from
expensive traversal.

## Remaining limits

The snapshots are bounded modeled investigations, not complete system exports.
Stable entity/relationship identity is assumed across configurations. Comparison
does not evaluate policy predicates, runtime enforcement, or all configuration
changes, and cannot attribute causality. The digest verifier authenticates no
source; it checks consistency with the supplied digest. Concurrent writers and
direct database tampering are outside the supported investigation model.

Level 5 is complete within this documented structural scope. Level 6's CLI report
polish, query cookbook, and optional visualization remain unimplemented.

## Skills used

`git-discipline`, `working-on-main`, `software-archaeology`,
`abductive-engineering`, `audit-before-patch`, `surgical-patcher`,
`falsifiable-testing`, `destination-driven-construction`,
`secure-by-construction`, `decision-record-discipline`, `deterministic-core`,
`honest-degradation`, `llm-out-of-the-loop`, `versioned-schema-evolution`,
`resource-exhaustion-review`, and `validate-at-the-boundary`.
The independent reviewer additionally applied `red-team-auditing`.
