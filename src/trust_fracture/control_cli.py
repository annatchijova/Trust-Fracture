"""Presentation for sealed Level 5 structural reports; rules live in controls."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import click

from trust_fracture.controls import analyze_controls, compare_configurations
from trust_fracture.evidence import seal
from trust_fracture.graph_store import GraphStore, GraphStoreError
from trust_fracture.query import DEFAULT_MAX_HOPS


def _write_report(payload: dict[str, Any], out_path: str | None, databases: tuple[str, ...]) -> None:
    sealed = seal(payload, sealed_at=datetime.now(timezone.utc).isoformat())
    output = json.dumps(sealed.to_json_dict(), indent=2, sort_keys=True)
    if not out_path or out_path == '-':
        click.echo(output)
        return
    destination = Path(out_path)
    for database in databases:
        try:
            aliases = destination.samefile(database)
        except FileNotFoundError:
            aliases = False
        if aliases:
            raise click.ClickException('report output must differ from every evidence database')
    try:
        with click.open_file(out_path, 'w', encoding='utf-8', atomic=True) as stream:
            stream.write(output + '\n')
    except OSError as exc:
        # Preserve the correctly computed report even if persistence failed.
        click.echo(output)
        raise click.ClickException(f'could not save report; sealed report returned on stdout: {exc}') from exc
    click.echo(f'Sealed report written to {out_path} (WARN: structural_model_only)')


def register_control_commands(group: click.Group) -> None:
    """Register commands without creating a second CLI entry point."""

    @group.command('analyze-controls')
    @click.option('--database', 'database_path', required=True, type=click.Path(exists=True, dir_okay=False))
    @click.option('--source', 'source_id', required=True)
    @click.option('--target', 'target_id', required=True)
    @click.option('--control', 'control_ids', multiple=True, required=True, help='Control node ID; repeat for a joint cut.')
    @click.option('--max-hops', type=click.IntRange(1, GraphStore.MAX_ALLOWED_HOPS), default=DEFAULT_MAX_HOPS, show_default=True)
    @click.option('--out', 'out_path', type=click.Path(dir_okay=False), help='Sealed JSON output; default stdout.')
    def analyze_command(database_path: str, source_id: str, target_id: str, control_ids: tuple[str, ...], max_hops: int, out_path: str | None) -> None:
        """Evaluate hypothetical edge cuts; never asserts runtime protection."""
        try:
            with GraphStore(database_path, read_only=True) as store:
                report = analyze_controls(store, source_id, target_id, control_ids=control_ids, max_hops=max_hops)
        except GraphStoreError as exc:
            raise click.ClickException(str(exc)) from exc
        _write_report(report, out_path, (database_path,))

    @group.command('compare-configurations')
    @click.option('--before', 'before_path', required=True, type=click.Path(exists=True, dir_okay=False))
    @click.option('--after', 'after_path', required=True, type=click.Path(exists=True, dir_okay=False))
    @click.option('--source', 'source_id', required=True)
    @click.option('--target', 'target_id', required=True)
    @click.option('--actor', 'actor_id', required=True)
    @click.option('--operation', 'operation_id', required=True)
    @click.option('--control', 'control_ids', multiple=True, required=True, help='Control node ID in the before graph.')
    @click.option('--comparison-id', required=True)
    @click.option('--max-hops', type=click.IntRange(1, GraphStore.MAX_ALLOWED_HOPS), default=DEFAULT_MAX_HOPS, show_default=True)
    @click.option('--out', 'out_path', type=click.Path(dir_okay=False), help='Sealed JSON output; default stdout.')
    def compare_command(before_path: str, after_path: str, source_id: str, target_id: str, actor_id: str, operation_id: str, control_ids: tuple[str, ...], comparison_id: str, max_hops: int, out_path: str | None) -> None:
        """Compare real graph snapshots against a hypothetical structural cut."""
        try:
            with GraphStore(before_path, read_only=True) as before, GraphStore(after_path, read_only=True) as after:
                report = compare_configurations(before, after, source_id=source_id, target_id=target_id, actor_id=actor_id, operation_id=operation_id, control_ids=control_ids, comparison_id=comparison_id, max_hops=max_hops)
        except GraphStoreError as exc:
            raise click.ClickException(str(exc)) from exc
        _write_report(report, out_path, (before_path, after_path))
