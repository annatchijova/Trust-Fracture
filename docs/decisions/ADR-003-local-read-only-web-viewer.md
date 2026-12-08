# ADR-003 — A local, read-only web viewer

Date: 2026-12-08
Status: accepted after independent design and implementation review
Reversibility: reversible; the viewer adds no persisted state and no new
schema. Removing it discards no evidence.

## Forces at the time

`docs/ARCHITECTURE.md`'s "What this architecture defers" section, `docs/REPORTING.md`'s
"Why this is deliberately small", and `docs/QUERY_COOKBOOK.md`'s closing
paragraph each independently recorded the same deferral: an interactive web
or graphical interface is deferred until static reports and the typed CLI
fail to answer a concrete investigative task, because it would add a second
execution surface, a second presentation path, and a server this project
had no concrete need for.

The author explicitly asked to improve "everything interface-related,"
including an interactive web interface, after being shown that this
reopens the recorded deferral. She confirmed, with that trade-off stated,
that she wants it now, scoped explicitly to: read-only, no new write path,
localhost-only by default. This ADR records that decision and the design
that answers the original three forces without abandoning them.

## Decision

Add a `serve` CLI command and a new `src/trust_fracture/web.py` module:
a stdlib-only (`http.server`, no new dependency, consistent with `ADR-001`),
single-threaded `HTTPServer`, GET-only, binding to loopback by default.

- **No second execution surface**: every route delegates to the exact same
  read-only functions the CLI already calls --
  `query.find_bounded_paths`, `authority.analyze_authority`,
  `boundaries.boundary_crossings`, and the newly-shared
  `findings.build_snapshot_payload` (promoted out of `controls.py`'s
  previously-private `_snapshot`, so both the comparison flow and this
  viewer build the same artifact shape from one function, not two).
- **No second presentation path**: the one route that shows a sealed
  artifact, `/seal-and-view`, calls `report.render_report` and returns its
  output unmodified, byte-for-byte (`tests/test_web.py`'s
  `test_seal_and_view_matches_render_report_byte_for_byte` proves this).
  Every other route is an intentionally unsealed, live read -- the same
  epistemic status the CLI's own `investigate`/`authority` commands already
  report, never stronger.
- **No server beyond what loopback-only, unauthenticated access implies**:
  `make_server` refuses any non-loopback bind address unless the caller
  passes `allow_non_loopback=True` (CLI: `--allow-non-loopback`). Nothing in
  this feature authenticates a request; loopback is the sole control.
- **Open-per-request `GraphStore`, never held across requests**: every
  route opens `GraphStore(path, read_only=True)` for exactly the duration
  of that one request, matching the short-lived-connection pattern every
  CLI command already uses, and respecting the documented "a concurrent
  writer is outside the supported snapshot model" constraint
  (`docs/CONTROL_ANALYSIS.md`). A single-threaded `HTTPServer` (not
  `ThreadingHTTPServer`) serializes requests, keeping at most one Relate
  connection open at a time from this process -- the simplest, most
  conservative choice given that constraint.
- **Clean errors, not crashes, on a locked store**: `GraphStore.__init__`
  and its internal `_execute` now translate every `relate.Error` (including
  a locked-storage error from a concurrent writer) into this project's own
  `GraphStoreError`. The viewer catches exactly that one type and returns a
  503 error page; this is why that persistence-layer fix shipped as a
  prerequisite for this ADR, not an independent nice-to-have.
- **No controls pages in v1**: no `/analyze-controls` or
  `/compare-configurations` route. A real need for either is a new,
  explicit addition, not something silently missing from this one.

## Alternatives rejected

- **A micro-framework dependency** (Flask, Bottle, etc.) — rejected per
  `ADR-001`'s stdlib-first philosophy; `http.server` is sufficient for
  GET-only routing with no templating engine needed.
- **A long-lived `GraphStore` held across requests, for speed** — rejected:
  it would hold a read lock open indefinitely across an unbounded number of
  requests, directly conflicting with the documented single-writer
  snapshot model. Open-per-request is slower but is the only pattern this
  project has already established as safe.
- **`ThreadingHTTPServer` for concurrency** — rejected for v1: concurrent
  requests would each open their own `GraphStore(read_only=True)`
  simultaneously. Relate's own single-writer constraint is about a
  concurrent *writer*, so concurrent readers are not inherently unsafe, but
  a single-threaded server is the more conservative default while this
  feature is new; revisit if real usage shows it matters.
- **Exposing `analyze-controls`/`compare-configurations` now** — rejected:
  a comparison needs two database handles and a materially different
  rendering surface; folding it in here would make this ADR answer two
  different, unrelated needs at once. Deferred, explicitly, to a future ADR.
- **Binding `0.0.0.0` by default, for convenience** — rejected: this is
  exactly the kind of exposure `docs/THREAT_MODEL.md` was silent on only
  because no server existed yet. Default-deny is the only defensible
  default for a feature with no authentication of its own.

## Assumption this rests on

The operator runs `trust-fracture serve` on a machine they trust, and
understands that anyone who can reach the bound address can read everything
this viewer exposes -- which is exactly what the CLI already exposes to
anyone with local access to the database file. Escaping loopback requires
an explicit, named flag passed at invocation time, not a persisted config
toggle that could be set once and forgotten.

## Consequences and revisit trigger

Accepted: the project now has an interactive way to browse bounded-path
investigations, authority assessments, and sealed snapshot findings without
running the CLI once per question or hand-writing `render-report` + a
browser refresh loop. No new persisted state, no new schema, no new write
path.

Revisit when: (a) a concrete, named investigative task needs
`analyze-controls`/`compare-configurations` reachable over HTTP; (b) the
viewer needs to be reachable off-loopback, which needs real authentication
-- a new ADR, not a flag; or (c) the open-per-request,
single-threaded-server pattern becomes a measured performance problem on a
real investigation's database size.

## Anchored at

`src/trust_fracture/web.py`, the `serve` CLI command (`src/trust_fracture/cli.py`),
`findings.build_snapshot_payload`, and `report.render_report`.
