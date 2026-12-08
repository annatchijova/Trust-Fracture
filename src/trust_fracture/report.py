"""Render sealed investigation reports as self-contained HTML.

The HTML is a presentation artifact. It verifies the supplied envelope before
rendering, but it never recomputes a finding, changes a verdict, or becomes a
source of truth. The complete sealed JSON remains the auditable artifact.
"""

from __future__ import annotations

from html import escape
from typing import Any

from trust_fracture.boundaries import BoundaryDefinition, boundary_for_edge
from trust_fracture.evidence import SealedFinding, verify_seal
from trust_fracture.schema import NodeType


MAX_VISUAL_PATHS = 24


class ReportError(ValueError):
    """Raised when a report envelope cannot be verified or rendered."""


def unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject duplicate members instead of accepting the parser's last value."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ReportError(f"duplicate JSON object member: {key!r}")
        result[key] = value
    return result


def _require_envelope(document: dict[str, Any]) -> SealedFinding:
    version = document.get("canonicalize_version")
    payload = document.get("payload")
    digest = document.get("digest")
    sealed_at = document.get("sealed_at", "")
    if version is None or not isinstance(payload, dict) or not isinstance(digest, str):
        raise ReportError("expected a sealed report with version, object payload, and digest")
    envelope = SealedFinding(
        canonicalize_version=version,
        payload=payload,
        digest=digest,
        sealed_at=sealed_at if isinstance(sealed_at, str) else "",
    )
    if not verify_seal(envelope):
        raise ReportError("report digest does not match its payload")
    return envelope


def _path_records(payload: dict[str, Any]) -> list[dict[str, Any]]:
    artifact = payload.get("artifact_type")
    if artifact == "configuration_comparison":
        before = payload.get("before", {})
        if not isinstance(before, dict) or not isinstance(before.get("payload"), dict):
            raise ReportError("configuration comparison has no valid before snapshot")
        paths = before["payload"].get("paths", [])
    elif artifact == "investigation_snapshot":
        paths = payload.get("paths", [])
    else:
        interrupted = payload.get("interrupted_paths", [])
        remaining = payload.get("remaining_paths", [])
        if not isinstance(interrupted, list) or not isinstance(remaining, list):
            raise ReportError("report path collections must be arrays")
        paths = interrupted + remaining
    if not isinstance(paths, list):
        raise ReportError("report snapshot paths must be an array")
    for path in paths:
        if not isinstance(path, dict) or not isinstance(path.get("nodes"), list):
            raise ReportError("each recorded path must contain a nodes array")
        for node in path["nodes"]:
            if not isinstance(node, dict) or not isinstance(node.get("id"), str) or not isinstance(node.get("type"), str):
                raise ReportError("each path node must contain string id and type")
    return paths


def _text(value: Any) -> str:
    return escape(str(value), quote=True)


def _summary(payload: dict[str, Any]) -> tuple[str, str, str, str, str]:
    artifact = str(payload.get("artifact_type", "investigation"))
    source = str(payload.get("source_id", ""))
    target = str(payload.get("target_id", ""))
    status = str(payload.get("status", ""))
    guarantee = str(payload.get("guarantee_level", ""))
    if artifact == "configuration_comparison":
        analysis = payload.get("control_analysis", {})
        if not isinstance(analysis, dict):
            raise ReportError("configuration comparison has no valid control analysis")
        source = str(analysis.get("source_id", source))
        target = str(analysis.get("target_id", target))
    elif artifact == "investigation_snapshot":
        finding = payload.get("finding", {})
        if not isinstance(finding, dict):
            raise ReportError("investigation snapshot has no valid finding")
        source = str(finding.get("source_id", source))
        target = str(finding.get("target_id", target))
        status = str(finding.get("epistemic_state", status))
        guarantee = "not recorded"
    return artifact, source, target, status, guarantee


def _boundary_between(previous: dict[str, Any], current: dict[str, Any]) -> BoundaryDefinition | None:
    """The formal trust boundary crossed between two consecutive path
    nodes, if any -- mirrors boundaries.boundary_crossings' own
    node-type lookup, so the exported picture never claims a crossing the
    CLI's text output (cli.py investigate_command) would not also report.
    Returns None, rather than raising, for a node type outside the known
    NodeType enum -- a malformed-but-digest-valid payload must still render."""
    try:
        source_type = NodeType(previous.get("type"))
        target_type = NodeType(current.get("type"))
    except ValueError:
        return None
    return boundary_for_edge(
        source_type, target_type, str(previous.get("id", "")), str(current.get("id", ""))
    )


def _svg(paths: list[dict[str, Any]]) -> str:
    shown = paths[:MAX_VISUAL_PATHS]
    width = 1100
    height = max(150, 90 * len(shown))
    parts = [
        f'<svg class="graph" viewBox="0 0 {width} {height}" role="img" '
        'aria-label="Bounded investigation paths">',
    ]
    for path_index, path in enumerate(shown):
        nodes = path.get("nodes", [])
        y = 45 + path_index * 90
        for index, node in enumerate(nodes):
            x = 90 + index * 190
            node_id = _text(node.get("id", ""))
            node_type = _text(node.get("type", "node"))
            if index:
                previous_x = x - 190 + 54
                boundary = _boundary_between(nodes[index - 1], node)
                if boundary is not None:
                    parts.append(
                        f'<line class="edge boundary-edge" x1="{previous_x}" y1="{y}" '
                        f'x2="{x - 54}" y2="{y}">'
                        f'<title>crosses boundary [{_text(boundary.boundary_id)}]: '
                        f'{_text(boundary.description)}</title></line>'
                    )
                else:
                    parts.append(
                        f'<line class="edge" x1="{previous_x}" y1="{y}" '
                        f'x2="{x - 54}" y2="{y}" />'
                    )
            parts.append(
                f'<rect class="node" x="{x - 54}" y="{y - 22}" width="108" height="44" rx="8" />'
            )
            parts.append(f'<text class="node-type" x="{x}" y="{y - 4}">{node_type}</text>')
            parts.append(f'<text class="node-id" x="{x}" y="{y + 12}">{node_id}</text>')
        if not nodes:
            parts.append(f'<text class="empty" x="24" y="{y}">No path nodes</text>')
    parts.append("</svg>")
    return "".join(parts)


def render_report(document: dict[str, Any]) -> str:
    """Return a verified, self-contained HTML view of a sealed report."""
    envelope = _require_envelope(document)
    payload = envelope.payload
    artifact, source, target, status, guarantee = _summary(payload)
    paths = _path_records(payload)
    if artifact == "investigation_snapshot":
        finding = payload.get("finding", {})
        limitations = finding.get("limitations", []) if isinstance(finding, dict) else []
    else:
        limitations = payload.get("limitations", [])
    if not isinstance(limitations, list):
        limitations = []
    digest = envelope.digest
    path_rows = []
    for index, path in enumerate(paths):
        nodes = path.get("nodes", [])
        chain = " → ".join(str(node.get("id", "")) for node in nodes)
        path_rows.append(
            f"<li><span>Path {index + 1}</span><code>{escape(chain)}</code></li>"
        )
    path_list = "".join(path_rows) or "<li>No bounded paths recorded.</li>"
    visual_note = (
        f"Showing {min(len(paths), MAX_VISUAL_PATHS)} of {len(paths)} paths in the diagram. "
        "The sealed JSON contains the complete bounded result."
        if len(paths) > MAX_VISUAL_PATHS
        else f"Showing all {len(paths)} bounded paths in the diagram."
    )
    limitations_html = "".join(f"<li>{escape(str(item))}</li>" for item in limitations)
    comparison_html = ""
    if artifact == "configuration_comparison":
        def count(name: str) -> int:
            value = payload.get(name, [])
            if not isinstance(value, list):
                raise ReportError(f"comparison field {name!r} must be an array")
            return len(value)

        comparison_html = f"""<section class="card"><h2>Configuration change</h2>
<div class="facts">
<div class="fact"><div class="label">Removed paths</div><strong>{count("removed_paths")}</strong></div>
<div class="fact"><div class="label">Added paths</div><strong>{count("added_paths")}</strong></div>
<div class="fact"><div class="label">Persisting paths</div><strong>{count("persisting_paths")}</strong></div>
<div class="fact"><div class="label">Model prediction</div><strong>{_text(payload.get("model_prediction_matches_after", "not recorded"))}</strong></div>
</div></section>"""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trust Fracture — {_text(artifact)}</title>
<style>
:root {{ color-scheme: light dark; font-family: system-ui, sans-serif; background: #f4f6f8; color: #17202a; }}
body {{ margin: 0; }}
main {{ max-width: 1180px; margin: 0 auto; padding: 2rem 1.25rem 4rem; }}
.masthead, .card {{ background: white; border: 1px solid #d8dee4; border-radius: 12px; padding: 1.25rem; margin-bottom: 1rem; }}
.masthead {{ border-top: 6px solid #c98218; }}
.label {{ color: #5b6770; font-size: .8rem; text-transform: uppercase; letter-spacing: .08em; }}
.status {{ display: inline-block; background: #fff1cf; border-radius: 999px; padding: .35rem .7rem; font-weight: 700; }}
.facts {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: .8rem; margin-top: 1rem; }}
.fact {{ background: #f4f6f8; border-radius: 8px; padding: .75rem; }}
code {{ overflow-wrap: anywhere; }}
.graph-wrap {{ overflow-x: auto; border: 1px solid #d8dee4; border-radius: 8px; background: #fbfcfd; padding: .5rem; }}
.graph {{ min-width: 720px; width: 100%; height: auto; }}
.edge {{ stroke: #8a96a3; stroke-width: 2; }}
.edge.boundary-edge {{ stroke: #c94a3b; stroke-width: 2.5; stroke-dasharray: 6 4; }}
.node {{ fill: #e7f0ff; stroke: #356ac3; stroke-width: 1.5; }}
.node-type, .node-id {{ fill: #17202a; text-anchor: middle; font-size: 11px; }}
.node-type {{ font-weight: 700; }}
.node-id {{ font-size: 10px; }}
li {{ margin: .45rem 0; }}
footer {{ color: #5b6770; font-size: .85rem; }}
@media (prefers-color-scheme: dark) {{
  :root {{ background: #141a20; color: #e4e9ee; }}
  .masthead, .card {{ background: #1c242c; border-color: #2d3942; }}
  .label {{ color: #8b98a3; }}
  .status {{ background: #4a3a16; color: #ffdf9e; }}
  .fact {{ background: #141a20; }}
  .graph-wrap {{ border-color: #2d3942; background: #11161b; }}
  .edge {{ stroke: #5c6a76; }}
  .edge.boundary-edge {{ stroke: #e5756a; }}
  .node {{ fill: #223047; stroke: #6f9eea; }}
  .node-type, .node-id {{ fill: #e4e9ee; }}
  footer {{ color: #8b98a3; }}
}}
</style>
</head>
<body>
<main>
<section class="masthead">
<div class="label">Trust Fracture · sealed presentation</div>
<h1>{_text(artifact)}</h1>
<span class="status">{_text(status)}</span>
<div class="facts">
<div class="fact"><div class="label">Guarantee level</div><code>{_text(guarantee or "not recorded")}</code></div>
<div class="fact"><div class="label">Source</div><code>{_text(source)}</code></div>
<div class="fact"><div class="label">Target</div><code>{_text(target)}</code></div>
<div class="fact"><div class="label">Digest</div><code>{_text(digest)}</code></div>
</div>
</section>
<section class="card"><h2>Bounded graph view</h2><p>{escape(visual_note)}</p><div class="graph-wrap">{_svg(paths)}</div></section>
{comparison_html}
<section class="card"><h2>Recorded paths</h2><ol>{path_list}</ol></section>
<section class="card"><h2>Limits of this report</h2><ul>{limitations_html or '<li>No limitations were recorded in the payload.</li>'}</ul></section>
<footer>This HTML is a read-only view. Verify the original JSON with <code>scripts/verify_finding.py</code>; the digest covers the sealed payload, not this presentation.</footer>
</main>
</body>
</html>
"""
