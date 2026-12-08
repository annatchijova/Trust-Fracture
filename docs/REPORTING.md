# Readable sealed reports

Trust Fracture keeps the sealed JSON as its auditable result and offers a
read-only HTML view for people. The HTML is generated from an already sealed
artifact; it never runs a graph query, changes an epistemic state, or writes
back to a Relate database.

## Generate a report

Create a sealed structural analysis or comparison first:

```bash
trust-fracture analyze-controls \
  --database "$workdir/before.rl" \
  --source source --target target \
  --control control-main --max-hops 4 \
  --out "$workdir/control.json"

trust-fracture render-report "$workdir/control.json" \
  --out "$workdir/control.html"
```

For a before/after comparison, pass the sealed comparison JSON to the same
`render-report` command. The output is one HTML file with inline CSS and SVG;
it has no network requests, JavaScript dependency, or external asset.

The page shows the artifact type, bounded source and target, status, digest,
the recorded path chains, a compact graph view, and the limitations carried by
the sealed payload. When a report has more than 24 paths, the diagram shows a
bounded visual sample and says so; the original JSON remains complete. Any
edge in the diagram that crosses a formally defined trust boundary
(`docs/THREAT_MODEL.md`) is drawn as a dashed, differently-colored line with
a tooltip naming the boundary -- the same crossings the `investigate` CLI
command already prints as text. The page also follows the viewer's OS/browser
dark-mode preference.

`render-report` also accepts a bare `investigation_snapshot` artifact -- the
same shape `compare-configurations` already nests inside a comparison's
`before`/`after` (built by `findings.build_snapshot_payload`), now also
renderable on its own. Its status column shows the underlying Level 3
epistemic state (`POTENTIAL_PATH`, `OBSERVED_FLOW`, etc.) rather than a
`guarantee_level`, since this artifact carries no separate guarantee field.
The `seal-finding` command's own output keeps its existing, separately
tested schema (`finding_id`/`path_node_ids`, no `artifact_type`) unchanged;
the Level 7 read-only web viewer (`docs/LEVELS.md`) is what currently
produces a standalone `investigation_snapshot` for this renderer.

Verify the JSON independently before sharing it:

```bash
python scripts/verify_finding.py "$workdir/control.json"
```

The verifier checks the payload digest. It does not certify the HTML, prove a
real-world control worked, or authenticate the source records. The HTML is a
convenient presentation beside the sealed artifact, not a replacement for it.

## Why this is deliberately small

The report view is intended to reduce the cost of inspecting evidence, not to
become a second application. The deterministic engine and the independent
verifier remain the authority. The query cookbook (`docs/QUERY_COOKBOOK.md`)
adds repeatable investigation recipes without a visual graph editor. A local,
read-only web viewer does now exist (`trust-fracture serve`,
[ADR-003](decisions/ADR-003-local-read-only-web-viewer.md)) -- it renders
sealed artifacts through this exact same `render_report` function, byte for
byte, so this stays the one presentation path rather than a second one.
