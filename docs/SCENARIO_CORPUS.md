# Investigation Scenario Corpus

The Level 4 fixture at `tests/fixtures/investigation_scenarios.json` contains
three synthetic investigation scenarios. Each has a vulnerable and a
protected graph variant:

| Scenario | Lower-trust input | Privileged operation |
|---|---|---|
| Tool output injection | Text returned by a web search tool | Read a synthetic credential |
| Retrieved document injection | A retrieved deployment guide | Publish a release |
| Confused deputy | A lower-trust tenant request | Export another tenant's data |

Each vulnerable graph has one five-edge route from the untrusted source to
the protected resource. The route crosses the content-to-execution,
agent-to-tool, and operation-to-resource boundaries. Each protected graph
retains the privileged operation but has no relationship connecting the
untrusted artifact to the agent. It therefore has no source-to-resource path
in this fixture. Each tool holds the permission required by its operation,
and each operation is governed by a synthetic policy. The authority command
can report permission possession and policy governance, but it does not
evaluate whether a specific input satisfies that policy.

These are graph exercises, not executed attacks. The content, resources,
permissions, and policies are synthetic. No trace events are included, so a
vulnerable graph must produce `POTENTIAL_PATH`, never `OBSERVED_FLOW` or
`VERIFIED_POLICY_VIOLATION`. A protected graph produces
`INSUFFICIENT_EVIDENCE` for the bounded search. That means the fixture has no
route within its model and hop limit; it is not proof that a real system is
safe.

The protected variants include a `Control` node to record the modeled
isolation intent. The current graph schema has no relationship that says a
control interrupts a particular route, and Level 4 does not evaluate control
effectiveness. Level 5 adds explicit candidate bindings and a separate two-route
[control comparison fixture](CONTROL_ANALYSIS.md). These Level 4 controls
retain their original descriptive-only meaning.

## Run an investigation

From the repository root, install the project in a Python 3.12 or later
virtual environment and load the synthetic catalog into a new database:

```bash
python -m pip install -e '.[dev]'
workdir=$(mktemp -d)
trust-fracture load tests/fixtures/investigation_scenarios.json \
  --database "$workdir/scenarios.rl"
```

Inspect the vulnerable tool-output route:

```bash
trust-fracture investigate --database "$workdir/scenarios.rl" \
  --source tool-output-vulnerable-source \
  --target tool-output-vulnerable-target \
  --max-hops 5
```

The route is structural. Seal the bounded result and verify the digest
independently:

```bash
trust-fracture seal-finding --database "$workdir/scenarios.rl" \
  --source tool-output-vulnerable-source \
  --target tool-output-vulnerable-target \
  --actor tool-output-vulnerable-tool \
  --operation tool-output-vulnerable-operation \
  --finding-id tool-output-vulnerable-example \
  --max-hops 5 \
  --out "$workdir/finding.json"

python scripts/verify_finding.py "$workdir/finding.json"
```

Use the `retrieved-document` or `confused-deputy` prefix to inspect the other
scenario pairs. Replace `vulnerable` with `protected` in each node ID to
inspect its disconnected-input variant. The integration tests exercise all
six variants through the CLI and independent verifier; the six negative
controls remain covered by `tests/test_negative_controls.py`.
