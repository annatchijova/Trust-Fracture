"""CLI-wide ergonomics: --version, and a single consistent error-reporting
convention (click.ClickException/UsageError, never a raw sys.exit or a
native Relate traceback) across every command that opens a GraphStore."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from click.testing import CliRunner

from trust_fracture.cli import main
from trust_fracture.graph_store import GraphStore
from trust_fracture.schema import NodeType

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def _expected_version() -> str:
    with open(PYPROJECT, "rb") as stream:
        version = tomllib.load(stream)["project"]["version"]
    assert isinstance(version, str)
    return version


def _corrupt_database(tmp_path: Path) -> Path:
    path = tmp_path / "bad.rl"
    path.write_text("not a relate bundle")
    return path


def _valid_database(tmp_path: Path) -> Path:
    path = tmp_path / "good.rl"
    with GraphStore(path) as store:
        store.create_node(NodeType.AGENT, "agent-1", provenance="t")
    return path


def test_version_option_reports_the_pyproject_version() -> None:
    result = CliRunner().invoke(main, ["--version"])
    assert result.exit_code == 0
    assert _expected_version() in result.output


@pytest.mark.parametrize(
    "arguments",
    [
        ["inspect", "--database", "{db}"],
        ["investigate", "--database", "{db}", "--source", "a", "--target", "b"],
        ["authority", "--database", "{db}", "--actor", "a", "--operation", "b"],
    ],
)
def test_read_only_commands_report_a_corrupt_database_cleanly(
    tmp_path: Path, arguments: list[str]
) -> None:
    database = _corrupt_database(tmp_path)
    resolved = [arg.format(db=database) for arg in arguments]
    result = CliRunner().invoke(main, resolved)
    assert result.exit_code == 1
    assert result.exception is not None
    # A ClickException renders as "Error: ..." on stderr; a raw crash would
    # instead show a relate/native traceback with no such prefix.
    assert "Error:" in result.output
    assert "Traceback" not in result.output


def test_load_reports_a_corrupt_database_cleanly(tmp_path: Path) -> None:
    database = _corrupt_database(tmp_path)
    fixture = Path(__file__).with_name("fixtures") / "negative_controls.json"
    result = CliRunner().invoke(
        main, ["load", str(fixture), "--database", str(database)]
    )
    assert result.exit_code == 1
    assert "Error:" in result.output
    assert "Traceback" not in result.output


def test_observe_rejects_bad_node_selection_as_a_usage_error(tmp_path: Path) -> None:
    database = _valid_database(tmp_path)
    result = CliRunner().invoke(
        main,
        [
            "observe",
            "--database",
            str(database),
            "--trace-event",
            "trace-1",
            "--observed-at",
            "2026-01-01T00:00:00Z",
            "--node",
            "agent-1",
        ],
    )
    assert result.exit_code == 2
    assert "--node requires at least two distinct IDs" in result.output
