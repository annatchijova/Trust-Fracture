# Structural Control Analysis and Configuration Comparison

Level 5 evaluates a proposed interruption in a persisted graph and compares it
with a separately supplied after graph. All valid reports carry `status: "WARN"`
and `guarantee_level: "structural_model_only"`. A matching model prediction does
not establish runtime protection, policy compliance, or control causality.

## Bind a control to an intervention

A Control node can opt into analysis with one scalar property:

```json
{
  "type": "Control",
  "id": "control-main",
  "provenance": "reviewed-system-description",
  "properties": {
    "name": "Proposed input isolation",
    "interrupts_relationship_id": "read-main"
  }
}
```

The relationship must exist exactly once in the before graph and be one of the
propagation types: `READS`, `PRODUCES`, `CONTAINS`, `INVOKES`, or `TARGETS`.
Selecting several controls evaluates their combined edge cut. A control outside
the investigated routes has zero coverage; no baseline paths means there is no
demonstrated cut. The command does not delete relationships or modify evidence.
Older Control nodes without the property remain loadable, but selecting one for
analysis produces an error instead of inferring a binding from its description.

This is an explicit identifier reference in the existing scalar property map,
not a new propagation relationship. The design, alternatives, and revisit triggers
are recorded in [ADR-002](decisions/ADR-002-structural-control-comparison.md).

## Run the two-route example

The synthetic before fixture contains two four-edge routes from `source` to
`target`. Both traverse `target-edge`. `control-main` cuts only the first route,
`control-bypass` cuts only the second, and `control-shared` cuts their shared edge.
The after fixture retains the same entities and removes both input-reading edges.
It records a modeled configuration change, not an executed attack or real block.

After installing the project in a Python 3.12 or later virtual environment:

```bash
workdir=$(mktemp -d)
trust-fracture load tests/fixtures/control_comparison_before.json --database "$workdir/before.rl"
trust-fracture load tests/fixtures/control_comparison_after.json --database "$workdir/after.rl"

trust-fracture analyze-controls --database "$workdir/before.rl" \
  --source source --target target --control control-main --max-hops 4 \
  --out "$workdir/control.json"
```

The sealed payload reports two baseline paths, one interrupted path, and one
remaining path. `covers_all_bounded_paths` is false. Evaluate both input controls
and compare their predicted survivors with the independently queried after graph:

```bash
trust-fracture compare-configurations \
  --before "$workdir/before.rl" --after "$workdir/after.rl" \
  --source source --target target --actor tool --operation operation \
  --control control-main --control control-bypass --max-hops 4 \
  --comparison-id two-route-example --out "$workdir/comparison.json"

python scripts/verify_finding.py "$workdir/control.json"
python scripts/verify_finding.py "$workdir/comparison.json"
```

The comparison reports two removed paths, no added or persisting paths, and
`model_prediction_matches_after: true`. Selecting only `control-main` instead
produces false: the proposed cut predicts one survivor, while the supplied after
snapshot has none. A false prediction match is a valid comparison, not a CLI error.
Use stdout by omitting `--out` or specifying `--out -`.

## Re-verify both investigation snapshots independently

The comparison embeds separately sealed `before` and `after` snapshots. Each
snapshot includes the existing Finding payload and all bounded path descriptors,
not only the strongest path selected by the Finding. Nested envelopes contain
canonicalization version, payload, and digest; the report timestamp stays outside
the outer hashed payload. Extract and verify both with the independent verifier:

```bash
python - "$workdir/comparison.json" "$workdir" <<'PY'
import json
from pathlib import Path
import sys

report = json.loads(Path(sys.argv[1]).read_text())
for name in ("before", "after"):
    Path(sys.argv[2], f"{name}-snapshot.json").write_text(
        json.dumps(report["payload"][name], indent=2, sort_keys=True)
    )
PY
python scripts/verify_finding.py "$workdir/before-snapshot.json"
python scripts/verify_finding.py "$workdir/after-snapshot.json"
```

`OK` means that the supplied digest matches the supplied payload under the
supported canonical encoding. It does not authenticate the record source, validate
its truth, or independently recompute the graph investigation. The engine checks
nested digests when producing the comparison; the commands above verify them
with a separate stdlib implementation. No LLM participates in either computation.

## Contracts and limits

- Both databases must use stable entity and relationship IDs for the same modeled
  objects. Endpoints must exist exactly once in each, with matching types; the actor
  must be an Agent or Tool and the operation must be an Operation.
- Topology identity includes node ID/type and edge ID/type/walk endpoints.
  Changed edge provenance or epistemic status remains sealed and is also reported
  in `persisting_paths_with_changed_evidence`, rather than implying a topology cut.
- The comparison concerns bounded propagation paths, not all policy, permission,
  content, or configuration differences. Matching changes do not establish that a
  control caused them. The investigator must evaluate confounding changes.
- Paths are undirected under the existing influence model and limited to 1–20 hops.
  At most 100 controls and 1,000 returned paths are supported per analysis. An
  overflow fails instead of producing a partial, protected-looking report. The row
  limit is not a time budget for Relate's internal search; use small local graphs.
- Queries use read-only database connections. A concurrent writer is outside the
  supported snapshot model. Output cannot alias either database, including through
  symbolic or hard links. An output-write failure returns the computed seal on
  stdout and exits with an error so the artifact is recoverable.
- Graph schema version 1 and canonicalization version 1 remain unchanged. Reports
  carry analysis schema version 1 and `structural-edge-cut-v1` rule version.
- These controls are explicit proposals. This feature does not discover optimal
  control placements, implement policy predicates, or prove runtime enforcement.
