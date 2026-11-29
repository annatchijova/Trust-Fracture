"""Verify that the CLI persists a trace observation as a unit."""

from pathlib import Path

from click.testing import CliRunner

from trust_fracture.cli import main
from trust_fracture.graph_store import GraphStore
from trust_fracture.schema import EpistemicStatus, RelationshipType


def test_failed_observation_leaves_no_trace_or_links(tmp_path: Path) -> None:
    runner = CliRunner()
    path = tmp_path / "observations.rl"
    database = ["--database", str(path)]
    fixture = Path(__file__).with_name("fixtures") / "minimal_scenario.json"
    loaded = runner.invoke(main, ["load", str(fixture), *database])
    assert loaded.exit_code == 0, loaded.output

    observation = [
        "observe", *database, "--trace-event", "trace-1",
        "--observed-at", "2026-11-21T00:00:00Z",
        "--node", "agent-1", "--node", "tool-1",
    ]
    failed = runner.invoke(main, [*observation, "--node", "missing-node"])
    assert failed.exit_code == 1
    assert "no node with id 'missing-node' exists" in failed.output

    with GraphStore(path, read_only=True) as store:
        assert store.get_node("trace-1") is None
        assert store.common_trace_events("agent-1", "tool-1") == ()

    retried = runner.invoke(main, observation)
    assert retried.exit_code == 0, (retried.output, retried.exception)
    with GraphStore(path, read_only=True) as store:
        assert store.common_trace_events("agent-1", "tool-1") == ("trace-1",)


def test_observation_relationship_id_collision_rolls_back_trace(tmp_path: Path) -> None:
    runner = CliRunner()
    path = tmp_path / "observations.rl"
    database = ["--database", str(path)]
    fixture = Path(__file__).with_name("fixtures") / "minimal_scenario.json"
    loaded = runner.invoke(main, ["load", str(fixture), *database])
    assert loaded.exit_code == 0, loaded.output

    with GraphStore(path) as store:
        store.create_relationship(
            RelationshipType.TARGETS,
            "agent-1",
            "tool-1",
            relationship_id="trace-1-observed-0",
            epistemic_status=EpistemicStatus.FACT,
            provenance="test-collision",
        )

    result = runner.invoke(main, [
        "observe", *database, "--trace-event", "trace-1",
        "--observed-at", "2026-11-21T00:00:00Z",
        "--node", "agent-1", "--node", "tool-1",
    ])
    assert result.exit_code == 1
    assert "relationship id 'trace-1-observed-0' already exists" in result.output

    with GraphStore(path, read_only=True) as store:
        assert store.get_node("trace-1") is None
        assert store.common_trace_events("agent-1", "tool-1") == ()
