"""CLI boundaries for structural reports, including recoverable save errors."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from trust_fracture.cli import main
from trust_fracture.evidence import seal
from trust_fracture.graph_store import GraphStore
from trust_fracture.loader import load_scenario_into_store

FIXTURE = Path(__file__).with_name('fixtures') / 'control_comparison_before.json'


def _database(tmp_path: Path) -> Path:
    database = tmp_path / 'evidence.rl'
    with GraphStore(database) as store:
        load_scenario_into_store(FIXTURE, store)
    return database


def _arguments(database: Path) -> list[str]:
    return ['analyze-controls', '--database', str(database), '--source', 'source', '--target', 'target', '--control', 'control-main', '--max-hops', '4']


def test_analysis_stdout_is_sealed_json_and_does_not_change_evidence(tmp_path: Path) -> None:
    database = _database(tmp_path)
    original = database.read_bytes()
    result = CliRunner().invoke(main, _arguments(database))
    assert result.exit_code == 0, (result.output, result.exception)
    document = json.loads(result.stdout)
    assert document['payload']['remaining_path_count'] == 1
    assert document['payload']['status'] == 'WARN'
    assert document['digest'] == seal(document['payload'], sealed_at='ignored').digest
    assert database.read_bytes() == original


def test_output_failure_returns_valid_computed_report_on_stdout(tmp_path: Path) -> None:
    database = _database(tmp_path)
    destination = tmp_path / 'absent-parent' / 'report.json'
    result = CliRunner().invoke(main, [*_arguments(database), '--out', str(destination)])
    assert result.exit_code == 1
    assert 'sealed report returned on stdout' in result.stderr
    document = json.loads(result.stdout)
    assert document['payload']['remaining_path_count'] == 1
    assert document['digest'] == seal(document['payload'], sealed_at='ignored').digest
    assert not destination.exists()


def test_invalid_selection_does_not_write_a_report(tmp_path: Path) -> None:
    database = _database(tmp_path)
    output = tmp_path / 'invalid.json'
    result = CliRunner().invoke(main, [*_arguments(database), '--control', 'missing', '--out', str(output)])
    assert result.exit_code == 1
    assert "Control 'missing'" in result.output
    assert not output.exists()


def test_analysis_refuses_to_overwrite_evidence(tmp_path: Path) -> None:
    database = _database(tmp_path)
    original = database.read_bytes()
    result = CliRunner().invoke(main, [*_arguments(database), '--out', str(database)])
    assert result.exit_code == 1
    assert 'output must differ' in result.output
    assert database.read_bytes() == original
