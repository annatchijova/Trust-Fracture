# Level 4 Security Review

**Date:** 2026-11-29  
**Base:** `main` at `f9e87a6`  
**Status:** Findings were recorded against the vulnerable base before
remediation. The correction and its independent red-team review are complete.

## Scope and threat model

This review covers scenario loading into Relate and the standalone sealed-finding
verifier. The attacker can supply or influence a scenario JSON file and can induce
an authorized operator to load it into a database that already contains data. The
attacker cannot modify the program, database files directly, or sealed artifacts
after they are created. The verification boundary is a consumer that runs the
standalone verifier and interprets its result.

## Findings

### L4-RT-01 — Scenario load could corrupt an existing graph on ID collisions

**Severity:** Medium (integrity and availability)  
**Epistemic level:** Confirmed by induction  
**Bucket:** Software vulnerability under the stated local-input threat model.

The loader validates duplicate IDs within the input document, then writes nodes
and relationships individually. It does not check IDs against the existing graph
or wrap the whole load in a transaction. The graph store's public write methods
also permit duplicate IDs, while relationship creation rejects endpoints that
resolve to more than one node. Relationship IDs are used later as unique evidence
references but were not checked against the stored graph.

**Prediction (stated before experiment):** Loading a valid scenario once into an
empty database succeeds. Loading it again fails when creating a relationship, but
leaves newly inserted duplicate nodes persisted.

**Induction:** On base `f9e87a6`, Python 3.12.3 and Relate 1.2.0, the first CLI
load of `tests/fixtures/minimal_scenario.json` exited 0. The second exited 1 with
`id 'agent-1' matches 2 nodes`, but duplicate Agent and Tool nodes remained
persisted; the original relationship remained. A second experiment loaded two
different node IDs with a relationship ID already present in the database; it
succeeded and produced two stored relationships with the same `id`
(`relationship_id_matches 2`). After the first remediation, an independent review
called `GraphStore.create_relationship` twice with different endpoints and the
same relationship ID; it again produced two matches. The same low-level method
permitted duplicate node IDs. These experiments used fresh temporary databases.

**Causal chains:** (1) input node IDs collide with stored IDs → node inserts
succeed → relationship endpoint uniqueness check fails → no transaction rolls
back the earlier inserts → future queries and writes see globally ambiguous node
IDs; (2) input relationship ID collides with a stored relationship → relationship
insert succeeds without uniqueness validation → later evidence lookup sees an
ambiguous relationship reference and fails closed.

**Severity update:** the low-level write methods made the invariant broader than
scenario ingestion. Any caller using `GraphStore` directly could create the same
corrupt state; the `observe` command was also vulnerable to a collision between
its caller-selected trace ID and a generated relationship ID. The remediation
therefore enforces uniqueness in `create_node` and `create_relationship`, as well
as preflighting scenario IDs transactionally.

**Reproduction:** the vulnerable behavior was induced at the recorded base
`f9e87a6` using fresh temporary databases. Regressions for the loader, direct
graph-store callers, and observation path are covered by
`.venv/bin/python -m pytest -q tests/test_loader.py tests/test_graph_store.py tests/test_observe_atomicity.py`.

### L4-RT-02 — Standalone verifier is digest-only by design

**Severity:** Informational (documented contract boundary)  
**Epistemic level:** Falsified as a schema-validation defect; confirmed as
digest-only behavior  
**Bucket:** Intended behavior / contract clarity, not a software vulnerability.

The verifier requires a supported canonicalization version, an object payload,
and a matching digest. It does not require a particular finding schema or
envelope metadata such as `sealed_at`. Existing tests intentionally verify a
generic payload (`{"decision": "verified"}`), so requiring the application
finding schema would break the current digest-verifier contract. The earlier
security interpretation is therefore falsified; the remaining issue is to make
the digest-only contract unmistakable to callers.

**Induction:** A JSON object containing `canonicalize_version`, an empty `payload`,
and the correct SHA-256 digest exits successfully with `OK`, as expected from a
digest-only verifier.

**Impact boundary:** `OK` confirms that the supplied payload bytes match the
supplied unkeyed digest under the supported canonical encoding. It does not prove
that the payload is a complete finding or that its claims are true. This finding
becomes security relevant only if a downstream consumer treats the digest check as
complete schema validation.

## Discarded vectors

| Vector | Result | Reason |
|---|---|---|
| Recompute a digest after changing a payload | Not a seal bypass | The digest is unkeyed and guarantees integrity only when the expected digest is trusted independently. |
| Change `sealed_at` | Expected behavior | It is explicitly outside the hashed payload. |
| Duplicate JSON object members, unsupported versions, nested floats | Rejected | Existing verifier validation rejects these cases. |

## Skills used

`abductive-engineering`, `red-team-auditing`, `attack-surface-triage`,
`hypothesis-driven-hunting`, `invariant-hunting`, `exploitability-triage`,
`audit-before-patch`, `atomic-state-mutation`, `surgical-patcher`,
`falsifiable-testing`, `working-on-main`, `forensic-logging-design`, and
`threat-attribution-restraint`.

## Remediation

`load_scenario_into_store` now wraps ID preflight and all node and relationship
writes in one `GraphStore.transaction()`. The preflight rejects node IDs and
relationship IDs already present in the database before inserting any scenario
data. `GraphStore.create_node` and `create_relationship` now enforce those global
uniqueness rules for every caller, including the observation path. A late
node-write failure is covered to confirm rollback of earlier writes.

Verification after remediation: full suite — 89 passed; `git diff --check` — clean.
Independent review confirmed duplicate-node,
duplicate-relationship, repeated-load, relationship-ID collision, and rollback
cases fail safely.

Residual risks: existing databases already containing duplicate IDs are rejected
when a conflicting write is attempted but are not repaired automatically. A
two-load concurrency probe produced one successful load and one `storage locked`
error, with no partial state from the failed load. The CLI does not retry that
error; the graph-store contract assumes one writer process per Relate's SDK
constraint.

The verifier remains digest-only by design. Consumers that require complete
finding-schema validation must perform that separately; `OK` must be interpreted
as digest match only.
