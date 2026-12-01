# Level 4 Corpus Validation

Date: 2026-12-01
Base commit: `84ff457`
Scope: the pending synthetic scenario corpus, its CLI integration tests,
and its documentation. The earlier loader and verifier review remains in
[SECURITY_REVIEW_LEVEL4.md](SECURITY_REVIEW_LEVEL4.md).

## Observation and hypothesis

The working tree added three scenario pairs and marked Level 4 complete.
That status alone did not establish that the fixtures exercised the real
CLI, persisted graph, finding builder, and independent verifier.

Hypothesis: each vulnerable variant contains a five-edge structural route;
each protected variant has existing but disconnected source and target
nodes. Without trace events, the former must remain `POTENTIAL_PATH` and
the latter must yield `INSUFFICIENT_EVIDENCE` within the specified hop limit.
The simpler rival was that apparent protection came from missing endpoints
rather than a modeled disconnection.

## Independent review and correction

A separate reviewer inspected the corpus, tests, documentation, and relevant
production contracts. The review identified a test-oracle gap: the protected
cases did not assert that the requested endpoints existed. The implementer
verified this against the live test and reproduced it by removing the protected
tool-output source and its incident relationship in a temporary fixture. The
original test still passed.

The minimal correction opens the loaded graph read-only and asserts that both
endpoints exist before investigation. The same temporary mutation then fails
at the source-existence assertion. The reviewer inspected the final patch and
approved closure of this finding, with no additional findings reported.

The test edit used unique anchors, a reviewed dry-run diff, a backup outside
the repository, and Python AST validation. No production code changed.

## Verification

- Scenario and negative-control tests: 13 passed.
- Complete suite after the correction: 89 passed, no skips.
- Static checking: `python -m mypy src` succeeded for all 12 source files.
- A temporary fixture mutation restored the protected tool-output `READS`
  relationship. The integration test failed because it found one route where
  zero were expected. The repository fixture was not modified.
- A temporary fixture mutation removed the protected source and its incident
  relationship. It passed before the correction and failed afterwards.
- All six scenario digests matched across separate CLI processes with
  `PYTHONHASHSEED=1` and `2` and reversed node and relationship insertion order.
  All 12 resulting artifacts passed the standalone verifier in isolated Python
  processes using `-I -S`.

## Limits and next level

These fixtures are graph exercises, not executed attacks or evidence of real
control effectiveness. The three pairs share a topology while varying the
scenario content and policy. Controls record isolation intent; the schema does
not yet connect a control to the relationship it interrupts. No trace events
are fabricated, and no scenario establishes a verified policy violation.

Digest verification establishes consistency with the supplied digest under the
supported canonical encoding. It does not authenticate the evidence source or
prove a claim true. The mutation checks cover the protected tool-output case;
they are not an exhaustive mutation audit.

Level 4 is validated within these limits. Level 5 remains unimplemented: explicit
control-to-path analysis and auditable before/after comparison are the next work.

## Skills used

`software-archaeology`, `git-discipline`, `abductive-engineering`,
`audit-before-patch`, `falsifiable-testing`, `destination-driven-construction`,
and `surgical-patcher`. The independent reviewer additionally applied
`red-team-auditing`.
