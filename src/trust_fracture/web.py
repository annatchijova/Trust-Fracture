"""Level 7: a local, read-only HTML viewer over an existing database.

Per ADR-003 (docs/decisions/ADR-003-local-read-only-web-viewer.md), this
module reopens a deferral recorded in docs/ARCHITECTURE.md's "What this
architecture defers", docs/REPORTING.md, and docs/QUERY_COOKBOOK.md -- by
the project author's explicit, informed decision, not a silent reversal.

Non-negotiables carried over from that decision, enforced here:

- GET-only. There is no write endpoint: no load, observe, seal-finding-to-
  disk, or controls analysis page. A concrete need for those is a future
  ADR, not an omission to quietly fill in later.
- Every route opens its own `GraphStore(path, read_only=True)` for exactly
  the duration of that one request -- never a connection held open across
  requests -- matching the short-lived-connection pattern every CLI command
  already uses, and respecting the documented "a concurrent writer is
  outside the supported snapshot model" constraint
  (docs/CONTROL_ANALYSIS.md).
- Binds to loopback only, unless the caller explicitly passes
  `allow_non_loopback=True`. Nothing here authenticates a request; loopback
  is the sole access control.
- Exactly one presentation path for a sealed artifact: /seal-and-view calls
  trust_fracture.report.render_report and returns its output verbatim. No
  second HTML template for sealed data exists anywhere in this module.
"""

from __future__ import annotations

import html
import ipaddress
import socket
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

from trust_fracture.authority import analyze_authority
from trust_fracture.boundaries import boundary_crossings
from trust_fracture.evidence import seal
from trust_fracture.findings import build_snapshot_payload
from trust_fracture.graph_store import GraphStore, GraphStoreError
from trust_fracture.query import DEFAULT_MAX_HOPS, find_bounded_paths
from trust_fracture.report import render_report
from trust_fracture.schema import NodeType

# This viewer's own artifact-version tags for a bare (not comparison-nested)
# investigation_snapshot. Distinct from controls.ANALYSIS_RULE_VERSION
# ("structural-edge-cut-v1"), which describes a control-cut analysis and
# would misdescribe a plain bounded-path snapshot that involves no control.
SNAPSHOT_SCHEMA_VERSION = "1"
SNAPSHOT_RULE_VERSION = "bounded-path-snapshot-v1"


class WebViewerError(ValueError):
    """Raised for a request this viewer refuses to serve: a bad bind
    address, a missing/invalid query parameter, or an out-of-range
    max_hops. Rendered as a clean 400 response, never a traceback."""


def _is_loopback(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise WebViewerError(f"cannot resolve host {host!r}: {exc}") from exc
    for info in infos:
        raw_address = info[4][0]
        address = str(raw_address).split("%", 1)[0]
        if not ipaddress.ip_address(address).is_loopback:
            return False
    return True


def _page(title: str, body: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
:root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
body {{ margin: 0; background: #f4f6f8; color: #17202a; }}
main {{ max-width: 900px; margin: 0 auto; padding: 2rem 1.25rem 4rem; }}
h1 {{ font-size: 1.4rem; }}
form {{ display: grid; gap: .5rem; max-width: 420px; margin: 1rem 0; padding: 1rem;
       border: 1px solid #d8dee4; border-radius: 8px; }}
label {{ display: grid; gap: .25rem; font-size: .9rem; }}
input {{ padding: .4rem; }}
button {{ padding: .5rem; cursor: pointer; }}
code {{ overflow-wrap: anywhere; }}
.error {{ border-left: 4px solid #c94a3b; padding: .75rem 1rem; background: #fdecea; }}
.note {{ color: #5b6770; font-size: .85rem; }}
@media (prefers-color-scheme: dark) {{
  body {{ background: #141a20; color: #e4e9ee; }}
  form {{ border-color: #2d3942; }}
  .error {{ background: #3a1e1b; }}
  .note {{ color: #8b98a3; }}
}}
</style>
</head>
<body><main>{body}</main></body>
</html>
"""


def _error_page(status_name: str, message: str) -> str:
    return _page(
        f"Trust Fracture -- {status_name}",
        f'<div class="error"><h1>{html.escape(status_name)}</h1>'
        f"<p>{html.escape(message)}</p>"
        f'<p><a href="/">Back</a></p></div>',
    )


def _parse_max_hops(query: dict[str, str]) -> int:
    raw = query.get("max_hops")
    if raw is None or raw == "":
        return DEFAULT_MAX_HOPS
    try:
        value = int(raw)
    except ValueError as exc:
        raise WebViewerError(f"max_hops must be an integer, got {raw!r}") from exc
    if not 1 <= value <= GraphStore.MAX_ALLOWED_HOPS:
        raise WebViewerError(
            f"max_hops must be between 1 and {GraphStore.MAX_ALLOWED_HOPS}"
        )
    return value


def _require(query: dict[str, str], *names: str) -> None:
    missing = [name for name in names if not query.get(name)]
    if missing:
        raise WebViewerError(f"missing required parameter(s): {', '.join(missing)}")


def _render_index(database_path: str) -> str:
    with GraphStore(database_path, read_only=True) as store:
        counts = [(node_type.value, store.count_nodes(node_type)) for node_type in NodeType]
    rows = "".join(f"<li>{html.escape(name)}: {count}</li>" for name, count in counts if count)
    body = f"""
<h1>Trust Fracture -- read-only viewer</h1>
<p class="note">A local, read-only view over an existing investigation database. No write
operation is reachable from this page: no load, observe, seal-finding-to-disk, or controls
analysis. See <code>docs/decisions/ADR-003-local-read-only-web-viewer.md</code>.</p>
<h2>Node counts</h2>
<ul>{rows or "<li>No nodes persisted yet.</li>"}</ul>
<h2>Investigate a bounded path (unsealed)</h2>
<form method="get" action="/investigate">
<label>Source <input name="source" required></label>
<label>Target <input name="target" required></label>
<label>Max hops <input name="max_hops" type="number" value="{DEFAULT_MAX_HOPS}"></label>
<button type="submit">Investigate</button>
</form>
<h2>Check authority (unsealed)</h2>
<form method="get" action="/authority">
<label>Actor <input name="actor" required></label>
<label>Operation <input name="operation" required></label>
<button type="submit">Check</button>
</form>
<h2>Seal and view a finding</h2>
<form method="get" action="/seal-and-view">
<label>Source <input name="source" required></label>
<label>Target <input name="target" required></label>
<label>Actor <input name="actor" required></label>
<label>Operation <input name="operation" required></label>
<label>Finding ID <input name="finding_id" required></label>
<label>Max hops <input name="max_hops" type="number" value="{DEFAULT_MAX_HOPS}"></label>
<button type="submit">Seal and view</button>
</form>
"""
    return _page("Trust Fracture -- viewer", body)


def _render_investigate(database_path: str, query: dict[str, str]) -> str:
    _require(query, "source", "target")
    max_hops = _parse_max_hops(query)
    with GraphStore(database_path, read_only=True) as store:
        result = find_bounded_paths(store, query["source"], query["target"], max_hops=max_hops)
        items = []
        for index, path in enumerate(result.paths):
            chain = " &rarr; ".join(
                f"{html.escape(node.node_type.value)}:{html.escape(node.node_id)}"
                for node in path.nodes
            )
            crossings = "".join(
                f"<li>crosses boundary [{html.escape(boundary.boundary_id)}] at "
                f"{html.escape(edge.source_id)} &rarr; {html.escape(edge.target_id)} "
                f"({html.escape(boundary.description)})</li>"
                for edge, boundary in boundary_crossings(path)
            )
            items.append(
                f"<li><p>path {index}: {chain}</p>"
                f"<p>all edges stored as fact: {path.all_facts}</p>"
                f"<ul>{crossings}</ul></li>"
            )
    body = f"""
<h1>Bounded path investigation</h1>
<p class="note">Unsealed, structural-possibility-only result -- equivalent to
<code>trust-fracture investigate</code>. Reachability is not proof of exploitability.</p>
<p>source: <code>{html.escape(result.source_id)}</code> &middot; target: <code>{html.escape(result.target_id)}</code></p>
<p>epistemic_label: {html.escape(result.EPISTEMIC_LABEL)}</p>
<p>paths found: {len(result.paths)} (max_hops={max_hops})</p>
<ol>{"".join(items) or "<li>No bounded paths found.</li>"}</ol>
<p><a href="/">Back</a></p>
"""
    return _page("Trust Fracture -- investigate", body)


def _render_authority(database_path: str, query: dict[str, str]) -> str:
    _require(query, "actor", "operation")
    with GraphStore(database_path, read_only=True) as store:
        assessment = analyze_authority(store, query["actor"], query["operation"])
    body = f"""
<h1>Authority assessment</h1>
<p class="note">Unsealed -- equivalent to <code>trust-fracture authority</code>. Possessing a
permission is never collapsed into "authorized".</p>
<p>{html.escape(assessment.note)}</p>
<p><a href="/">Back</a></p>
"""
    return _page("Trust Fracture -- authority", body)


def _render_seal_and_view(database_path: str, query: dict[str, str]) -> str:
    _require(query, "source", "target", "actor", "operation", "finding_id")
    max_hops = _parse_max_hops(query)
    with GraphStore(database_path, read_only=True) as store:
        result = find_bounded_paths(store, query["source"], query["target"], max_hops=max_hops)
        payload = build_snapshot_payload(
            store,
            result,
            actor_id=query["actor"],
            operation_id=query["operation"],
            finding_id=query["finding_id"],
            analysis_schema_version=SNAPSHOT_SCHEMA_VERSION,
            analysis_rule_version=SNAPSHOT_RULE_VERSION,
        )
    sealed = seal(payload, sealed_at=datetime.now(timezone.utc).isoformat())
    # The one presentation path for sealed artifacts: render_report's output
    # is returned unmodified, byte-for-byte -- no second HTML template here.
    return render_report(sealed.to_json_dict())


_ROUTES = {
    "/investigate": _render_investigate,
    "/authority": _render_authority,
    "/seal-and-view": _render_seal_and_view,
}


def _make_handler(database_path: str) -> type[BaseHTTPRequestHandler]:
    class ReadOnlyRequestHandler(BaseHTTPRequestHandler):
        server_version = "TrustFractureViewer/1"

        def do_GET(self) -> None:  # noqa: N802 (BaseHTTPRequestHandler's own naming)
            parsed = urllib.parse.urlsplit(self.path)
            query = {key: values[0] for key, values in urllib.parse.parse_qs(parsed.query).items()}
            try:
                if parsed.path == "/":
                    body = _render_index(database_path)
                elif parsed.path in _ROUTES:
                    body = _ROUTES[parsed.path](database_path, query)
                else:
                    self._respond(404, _error_page("not found", f"no route for {parsed.path!r}"))
                    return
            except WebViewerError as exc:
                self._respond(400, _error_page("bad request", str(exc)))
                return
            except GraphStoreError as exc:
                # Covers a concurrent-writer "storage locked" failure too,
                # per graph_store.GraphStore's relate.Error translation --
                # this is why that fix is a prerequisite for this module.
                self._respond(503, _error_page("persistence error", str(exc)))
                return
            self._respond(200, body)

        def _respond(self, status: int, body: str) -> None:
            encoded = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    return ReadOnlyRequestHandler


def make_server(
    database_path: str,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    allow_non_loopback: bool = False,
) -> HTTPServer:
    """Construct, but do not start, a read-only viewer server. Refuses a
    non-loopback bind address unless allow_non_loopback=True -- this viewer
    has no authentication; loopback is its only access control."""
    if not allow_non_loopback and not _is_loopback(host):
        raise WebViewerError(
            f"refusing to bind host {host!r}: not a loopback address, and this "
            "viewer has no authentication of its own (see ADR-003). Pass "
            "--allow-non-loopback to override, as a deliberate, explicit choice."
        )
    handler = _make_handler(str(database_path))
    return HTTPServer((host, port), handler)


def run(
    database_path: str,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    allow_non_loopback: bool = False,
) -> None:
    server = make_server(
        database_path, host=host, port=port, allow_non_loopback=allow_non_loopback
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()
