"""Level 1 CLI: load a scenario description and inspect the persisted graph.

Per docs/ARCHITECTURE.md layer 7: this layer renders what lower layers
already computed or persisted; it does not compute a verdict itself (there
is no verdict yet at Level 1 -- that is Level 3).
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import click

from trust_fracture.authority import analyze_authority
from trust_fracture.boundaries import boundary_crossings
from trust_fracture.control_cli import register_control_commands
from trust_fracture.evidence import seal
from trust_fracture.findings import build_finding
from trust_fracture.graph_store import GraphStore, GraphStoreError
from trust_fracture.ingestion import IngestionError
from trust_fracture.loader import load_scenario_into_store
from trust_fracture.normalization import NormalizationError
from trust_fracture.otel_ingestion import OtelIngestionError, ingest_otlp_trace_file
from trust_fracture.query import DEFAULT_MAX_HOPS, find_bounded_paths
from trust_fracture.report import ReportError, render_report, unique_json_object
from trust_fracture.schema import NodeType
from trust_fracture.web import WebViewerError, make_server

# Strips C0 control characters -- ESC (\x1b, the introducer of both the CSI
# and OSC escape sequences a terminal interprets) and newline/carriage
# return included -- from CLI text built from untrusted trace content
# before it reaches click.echo. Click's own stripping
# (click._compat.strip_ansi / should_strip_ansi) only removes CSI
# sequences, only when stdout is not a tty, and never touches OSC
# sequences in any case (confirmed by reading click's source, not
# assumed) -- so an attacker-controlled span name reaches a real
# interactive terminal completely unfiltered. Without this, a span name
# can retitle the operator's terminal window or repaint the screen via
# ANSI/OSC, or -- with no escape sequence at all -- forge an entire fake
# "[recorded] ..." status line via an embedded newline. Both reproduced
# independently against this CLI before this fix existed.
_TERMINAL_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _sanitize_for_terminal(text: str) -> str:
    return _TERMINAL_CONTROL_CHARS_RE.sub("", text)


@click.group()
@click.version_option(package_name="trust-fracture")
def main() -> None:
    """Trust Fracture: graph-based investigation of trust-boundary
    violations in AI agent systems."""


@main.command("load")
@click.argument("scenario_file", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--database",
    "database_path",
    required=True,
    type=click.Path(dir_okay=False),
    help="Relate database path to load the scenario into (created if absent).",
)
def load_command(scenario_file: str, database_path: str) -> None:
    """Ingest and persist a scenario description file."""
    try:
        with GraphStore(database_path) as store:
            graph = load_scenario_into_store(scenario_file, store)
    except (IngestionError, NormalizationError, GraphStoreError) as exc:
        raise click.ClickException(str(exc)) from exc

    click.echo(
        f"Loaded {len(graph.nodes)} node(s) and {len(graph.relationships)} "
        f"relationship(s) from {scenario_file} into {database_path}"
    )


@main.command("inspect")
@click.option(
    "--database",
    "database_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False),
    help="Relate database path to inspect.",
)
def inspect_command(database_path: str) -> None:
    """Print node counts per type for an existing database, read-only."""
    try:
        with GraphStore(database_path, read_only=True) as store:
            for node_type in NodeType:
                count = store.count_nodes(node_type)
                if count:
                    click.echo(f"{node_type.value}: {count}")
    except GraphStoreError as exc:
        raise click.ClickException(str(exc)) from exc


@main.command("investigate")
@click.option(
    "--database",
    "database_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False),
    help="Relate database path to investigate, read-only.",
)
@click.option("--source", "source_id", required=True, help="Untrusted source node id.")
@click.option("--target", "target_id", required=True, help="Privileged operation node id.")
@click.option(
    "--max-hops",
    default=DEFAULT_MAX_HOPS,
    show_default=True,
    help="Upper bound on path length (bounded reachability, not shortest path).",
)
def investigate_command(
    database_path: str, source_id: str, target_id: str, max_hops: int
) -> None:
    """Bounded reachability + trust-boundary crossings between a source
    and an operation. Never claims more than structural possibility."""
    try:
        with GraphStore(database_path, read_only=True) as store:
            result = find_bounded_paths(store, source_id, target_id, max_hops=max_hops)

            click.echo(f"epistemic_label: {result.EPISTEMIC_LABEL}")
            click.echo(f"paths found: {len(result.paths)} (max_hops={max_hops})")

            for index, path in enumerate(result.paths):
                node_chain = " -> ".join(f"{n.node_type.value}:{n.node_id}" for n in path.nodes)
                click.echo(f"\npath {index}: {node_chain}")
                click.echo(f"  all edges stored as fact: {path.all_facts}")
                for edge, boundary in boundary_crossings(path):
                    click.echo(
                        f"  crosses boundary [{boundary.boundary_id}] at "
                        f"{edge.source_id} -> {edge.target_id} ({boundary.description})"
                    )
    except GraphStoreError as exc:
        raise click.ClickException(str(exc)) from exc


@main.command("authority")
@click.option(
    "--database",
    "database_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False),
    help="Relate database path to investigate, read-only.",
)
@click.option("--actor", "actor_id", required=True, help="Agent or tool node id.")
@click.option("--operation", "operation_id", required=True, help="Operation node id.")
def authority_command(database_path: str, actor_id: str, operation_id: str) -> None:
    """Permission possession vs. policy governance for one actor/operation
    pair. Never collapses either into 'authorized'."""
    try:
        with GraphStore(database_path, read_only=True) as store:
            assessment = analyze_authority(store, actor_id, operation_id)
            click.echo(assessment.note)
    except GraphStoreError as exc:
        raise click.ClickException(str(exc)) from exc


@main.command("observe")
@click.option(
    "--database",
    "database_path",
    required=True,
    type=click.Path(dir_okay=False),
    help="Relate database path to record the observation into.",
)
@click.option("--trace-event", "trace_event_id", required=True, help="TraceEvent node id.")
@click.option(
    "--observed-at",
    required=True,
    help="ISO 8601 observation timestamp with an explicit UTC offset (such as Z or -03:00).",
)
@click.option(
    "--node",
    "node_ids",
    required=True,
    multiple=True,
    help="A node id observed in this trace event (repeatable, at least 2).",
)
@click.option("--relationship", "relationship_id", help="ID of the specific structural relationship observed.")
def observe_command(
    database_path: str,
    trace_event_id: str,
    observed_at: str,
    node_ids: tuple[str, ...],
    relationship_id: str | None,
) -> None:
    """Record a real TraceEvent and link the nodes observed together in
    it (docs/EPISTEMIC_MODEL.md, B -> C evidence). This is the only
    command that lets a path be promoted past structural possibility."""
    if len(node_ids) < 2 or len(set(node_ids)) != len(node_ids):
        raise click.UsageError("--node requires at least two distinct IDs without repeats")
    if relationship_id is not None and len(node_ids) != 2:
        raise click.UsageError("--relationship requires exactly two endpoint nodes")

    try:
        with GraphStore(database_path) as store:
            store.record_observation(
                trace_event_id,
                observed_at,
                node_ids,
                relationship_id=relationship_id,
                provenance="cli-observe",
            )
    except GraphStoreError as exc:
        raise click.ClickException(str(exc)) from exc

    click.echo(f"Recorded {trace_event_id} observing {len(node_ids)} node(s)")


@main.command("ingest-otel")
@click.argument("trace_file", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--database",
    "database_path",
    required=True,
    type=click.Path(dir_okay=False),
    help="Relate database path to record observations into.",
)
def ingest_otel_command(trace_file: str, database_path: str) -> None:
    """Record real TraceEvents from an OTLP/JSON trace export's
    gen_ai.execute_tool spans (docs/EPISTEMIC_MODEL.md, B -> C evidence),
    for every span whose tool and agent names match existing graph nodes.
    Does the same thing `observe` does by hand, from a real trace; reports
    every span it could not correlate instead of dropping it silently."""
    try:
        with GraphStore(database_path) as store:
            outcomes = ingest_otlp_trace_file(trace_file, store)
    except (OtelIngestionError, GraphStoreError) as exc:
        raise click.ClickException(str(exc)) from exc

    for outcome in outcomes:
        line = f"[{outcome.status}] {outcome.span_name} ({outcome.trace_event_id}): {outcome.reason}"
        click.echo(_sanitize_for_terminal(line))

    recorded = sum(1 for outcome in outcomes if outcome.status == "recorded")
    click.echo(f"{recorded} of {len(outcomes)} execute_tool span(s) recorded as evidence")


@main.command("seal-finding")
@click.option(
    "--database",
    "database_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False),
    help="Relate database path to investigate, read-only.",
)
@click.option("--source", "source_id", required=True, help="Untrusted source node id.")
@click.option("--target", "target_id", required=True, help="Node id to investigate reachability toward.")
@click.option("--actor", "actor_id", required=True, help="The actor invoking the operation.")
@click.option("--operation", "operation_id", required=True, help="Operation node id.")
@click.option("--finding-id", required=True, help="Unique id for this finding.")
@click.option("--max-hops", default=DEFAULT_MAX_HOPS, show_default=True)
@click.option(
    "--out",
    "out_path",
    type=click.Path(dir_okay=False),
    help="Write the sealed finding as JSON to this path (default: stdout).",
)
def seal_finding_command(
    database_path: str,
    source_id: str,
    target_id: str,
    actor_id: str,
    operation_id: str,
    finding_id: str,
    max_hops: int,
    out_path: str | None,
) -> None:
    """Classify a source/target investigation into its strongest
    justified epistemic state and seal the result (CLAUDE.md 5.2):
    canonical serialization + SHA-256, verifiable independently with
    scripts/verify_finding.py."""
    with GraphStore(database_path, read_only=True) as store:
        path_result = find_bounded_paths(store, source_id, target_id, max_hops=max_hops)
        finding = build_finding(
            store, path_result, actor_id=actor_id, operation_id=operation_id, finding_id=finding_id
        )

    sealed_at = datetime.now(timezone.utc).isoformat()
    sealed = seal(finding.to_payload(), sealed_at=sealed_at)
    output = json.dumps(sealed.to_json_dict(), indent=2, sort_keys=True)

    if out_path and out_path != "-":
        destination = Path(out_path)
        try:
            aliases_database = destination.samefile(database_path)
        except FileNotFoundError:
            aliases_database = False
        if aliases_database:
            raise click.ClickException("finding output must differ from the evidence database")
        with click.open_file(out_path, "w", encoding="utf-8", atomic=True) as f:
            f.write(output)
        # RACCOON pass: the evidence database (GraphStore -> relate.connect)
        # gets 0600 from the relate-db SDK itself, unconditionally. This
        # exported file names the same real system's confirmed or
        # potential attack path -- residual information with the same
        # value to an adversary -- but inherited only the ambient umask
        # from click's atomic write, e.g. 0644/0664 on an ordinary
        # developer machine. Matched to the sibling artifact's own
        # protection level rather than left to depend on umask.
        os.chmod(out_path, 0o600)
        click.echo(f"Sealed finding ({finding.epistemic_state.value}) written to {out_path}")
    else:
        click.echo(output)


register_control_commands(main)


@main.command("render-report")
@click.argument("report_file", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--out",
    "out_path",
    type=click.Path(dir_okay=False),
    help="Write self-contained HTML to this path (default: stdout).",
)
def render_report_command(report_file: str, out_path: str | None) -> None:
    """Render a verified sealed JSON report as a self-contained HTML view."""
    try:
        with open(report_file, encoding="utf-8") as stream:
            document = json.load(stream, object_pairs_hook=unique_json_object)
        if not isinstance(document, dict):
            raise ReportError("report JSON must contain an object envelope")
        html = render_report(document)
    except (OSError, ValueError, ReportError) as exc:
        raise click.ClickException(f"cannot render report: {exc}") from exc

    if not out_path or out_path == "-":
        click.echo(html)
        return
    destination = Path(out_path)
    try:
        if destination.samefile(report_file):
            raise click.ClickException("HTML output must differ from the sealed JSON report")
    except FileNotFoundError:
        pass
    try:
        with click.open_file(out_path, "w", encoding="utf-8", atomic=True) as stream:
            stream.write(html)
        os.chmod(out_path, 0o600)  # RACCOON pass -- same reasoning as seal_finding_command
    except OSError as exc:
        click.echo(html)
        raise click.ClickException(
            f"could not save HTML; rendered report returned on stdout: {exc}"
        ) from exc
    click.echo(f"HTML report written to {out_path}")


@main.command("serve")
@click.option(
    "--database",
    "database_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False),
    help="Relate database path to serve, read-only.",
)
@click.option("--host", default="127.0.0.1", show_default=True, help="Bind address.")
@click.option("--port", default=8765, show_default=True, type=int, help="Bind port.")
@click.option(
    "--allow-non-loopback",
    is_flag=True,
    default=False,
    help="Required to bind any host other than loopback. This viewer has no "
    "authentication of its own; off by default.",
)
def serve_command(
    database_path: str, host: str, port: int, allow_non_loopback: bool
) -> None:
    """Start a local, read-only HTML viewer over an existing database
    (Level 7, docs/decisions/ADR-003-local-read-only-web-viewer.md). Serves
    only GET pages equivalent to investigate/authority/seal-finding; no
    write endpoint exists."""
    try:
        server = make_server(
            database_path, host=host, port=port, allow_non_loopback=allow_non_loopback
        )
    except WebViewerError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Serving {database_path!r} read-only on http://{host}:{port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
