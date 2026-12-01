# Level 6 Report Validation

Date: 2026-12-01
Base: `6a0a97d`

## Delivered slice

`render-report` reads a sealed JSON artifact, rejects duplicate members and
malformed path/node shapes, verifies the payload digest, and emits a
self-contained HTML document with inline CSS and SVG. It is a presentation
layer: it does not query Relate, recalculate a finding, modify the JSON, or
change the sealed status.

Configuration comparisons include explicit counts for removed, added, and
persisting paths, plus the structural model-prediction result. The guarantee
level is shown next to the status so a reader cannot mistake `WARN /
structural_model_only` for runtime control effectiveness.

## Verification

- Complete suite: **141 passed**, no skips.
- `python -m mypy src`: success for all 15 source modules.
- `git diff --check`: clean.
- The real CLI flow loaded the Level 5 fixture, produced a sealed control
  analysis, rendered HTML, and confirmed the output contained the SVG,
  guarantee level, and no external URLs.
- The original sealed JSON and evidence database remained byte-for-byte
  unchanged after rendering.
- A tampered payload was rejected by digest verification.
- Duplicate JSON members were rejected at the report boundary, matching the
  independent verifier's behavior.
- Hostile IDs and limitation text were HTML-escaped; a script payload did not
  appear as executable markup.
- A sealed but malformed path payload was rejected with a report error instead
  of producing a traceback.
- A comparison report visibly included removed/added/persisting counts and the
  model prediction result.

## Scope and remaining work

The HTML diagram is intentionally compact. It displays at most 24 paths and
states when the sealed JSON contains more; the JSON remains complete. The
renderer has no query-time authority and no interactive server. It does not
authenticate evidence sources beyond the existing digest contract.

The query cookbook is now available in [QUERY_COOKBOOK.md](QUERY_COOKBOOK.md).
An interactive web interface is still deferred until a concrete investigative
task shows that static reports are insufficient.

## Skills used

`readme-architecture`, `cognitive-load-in-pitch-visuals`, `destination-driven-construction`,
`decision-record-discipline`, `deterministic-core`, `secure-by-construction`,
`falsifiable-testing`, `audit-before-patch`, and `surgical-patcher`. An
independent reviewer additionally applied `red-teaming` review to the report
boundary.
