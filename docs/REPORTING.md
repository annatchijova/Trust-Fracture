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
bounded visual sample and says so; the original JSON remains complete.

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
verifier remain the authority. A future query cookbook can add repeatable
investigation recipes without adding a server or a visual graph editor.
