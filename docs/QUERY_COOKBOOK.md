# Trust Fracture Query Cookbook

This cookbook gives repeatable investigation recipes for the current graph
model. The CLI examples are the supported workflow exercised by the scenario
corpus. The Cypher snippets are readable translations of the same questions;
they remain illustrative until they are run against the exact Relate version
used by the project.

## Before querying

Create a temporary working directory and load a scenario into a Relate database:

```bash
workdir=$(mktemp -d)
trust-fracture load tests/fixtures/control_comparison_before.json \
  --database "$workdir/before.rl"
trust-fracture inspect --database "$workdir/before.rl"
```

The query layer is read-only. Keep the database and the sealed JSON report
together; the database is the input snapshot, while the sealed report is the
auditable output of a particular investigation.

## Recipe 1: bounded structural reachability

Question: can a modeled source reach a privileged operation through the
propagation relationships, within a bounded number of hops?

```bash
trust-fracture investigate --database "$workdir/before.rl" \
  --source source --target target --max-hops 4
```

Read the output as `structural_possibility`, not exploitability. The command
also reports whether every edge in each path is stored as a fact and which
formal trust boundaries the path crosses. A missing path means only that this
bounded query found none in this snapshot; it does not prove that no other
path, configuration, or execution exists.

Illustrative Cypher equivalent (not yet a live-dialect guarantee):

```cypher
MATCH p = (src {id: $source_id})-[:READS|PRODUCES|CONTAINS|INVOKES|TARGETS*1..4]-
          (op {id: $target_id})
RETURN p
```

## Recipe 2: separate possession from governance

Question: does an actor hold a permission, and which policy relationships
govern the operation? These are two different observations; neither alone is a
claim that the action was authorized.

```bash
trust-fracture authority --database "$workdir/before.rl" \
  --actor tool --operation operation
```

The command reports the possession/governance distinction. Investigate a real
authorization claim only after checking the relevant policy, context, and trace
evidence.

Illustrative Cypher for the stored relationships:

```cypher
MATCH (op:Operation {id: $operation_id})-[:REQUIRES_PERMISSION]->
      (perm:Permission)
OPTIONAL MATCH (actor)-[:HAS_PERMISSION]->(perm)
OPTIONAL MATCH (op)-[:GOVERNED_BY]->(policy:Policy)
RETURN op, perm, actor, policy
```

## Recipe 3: evaluate an explicit control cut

Question: which bounded paths would a named, modeled control interrupt?

```bash
trust-fracture analyze-controls --database "$workdir/before.rl" \
  --source source --target target --control control-main --max-hops 4 \
  --out "$workdir/control.json"
python scripts/verify_finding.py "$workdir/control.json"
trust-fracture render-report "$workdir/control.json" \
  --out "$workdir/control.html"
```

Repeat `--control` to evaluate a joint cut. The result is always
`WARN / structural_model_only`: it evaluates a proposed edge interruption in a
persisted graph and does not establish runtime enforcement, control causality,
or policy compliance. A control with no explicit relationship binding fails
closed rather than being inferred from its description.

## Recipe 4: compare independently queried snapshots

Question: does a proposed structural cut predict the difference between two
separately loaded graph snapshots?

```bash
trust-fracture load tests/fixtures/control_comparison_after.json \
  --database "$workdir/after.rl"
trust-fracture compare-configurations \
  --before "$workdir/before.rl" --after "$workdir/after.rl" \
  --source source --target target --actor tool --operation operation \
  --control control-main --control control-bypass --max-hops 4 \
  --comparison-id two-route-example --out "$workdir/comparison.json"
python scripts/verify_finding.py "$workdir/comparison.json"
trust-fracture render-report "$workdir/comparison.json" \
  --out "$workdir/comparison.html"
```

Inspect `removed_paths`, `added_paths`, `persisting_paths`, and
`model_prediction_matches_after`. A matching prediction is a structural
correspondence, not proof that the controls caused the observed change. Check
for confounding edits and verify the nested before/after seals independently.

## Recipe 5: read the evidence boundary

For any result, inspect these fields before summarizing it:

| Output or field | What it tells you | What it does not tell you |
|---|---|---|
| CLI `epistemic_label` | The strength of the query result's claim | That an execution occurred |
| CLI `all edges stored as fact` | Whether a returned path uses only fact-tagged edges | That the facts are true outside the snapshot |
| Graph edge `observed_at` / `run_id` | Which recorded observation supplied trace context | That an unobserved path is impossible |
| Report `guarantee_level` | The scope of the sealed analysis | Runtime effectiveness or authorization |
| Report `digest` | Whether the payload changed after sealing | Who originally supplied the evidence |

The project treats absence of evidence as an unconfirmed state, not as evidence
of absence. Preserve `WARN` or `ABSTAIN` when the available snapshot cannot
support a stronger statement.

## Limits and safe defaults

- Reachability is bounded to 1–20 hops. Control analyses cap returned paths at
  1,000; the basic `investigate` command currently has no path-count option.
  These are result budgets, not Relate query-time guarantees.
- The propagation query walks relationships without relying on their stored
  direction, because stored direction records who acted while the investigation
  asks where influence could travel.
- Direct Cypher is not a second decision engine. Use it to inspect a snapshot;
  use the typed Python query layer and sealed reports for conclusions.
- Do not paste secrets or untrusted text into hand-written query strings.
  Parameterize values and keep relationship types inside the closed schema enum.
- Verify every sealed JSON artifact with `scripts/verify_finding.py` before
  sharing its HTML presentation.

The cookbook deliberately stops short of an interactive *query* service: there
is still no endpoint that accepts an arbitrary Cypher string. `trust-fracture
serve` (Level 7, [ADR-003](decisions/ADR-003-local-read-only-web-viewer.md))
is an interactive, read-only *viewer* over the same fixed set of typed
operations this cookbook already documents (bounded investigate, authority,
and a sealed seal-and-view page) -- it answers "browse these results without
a CLI round-trip," not "run an ad hoc query." Direct Cypher remains for local
inspection only; conclusions still come from the typed Python query layer and
sealed reports.
