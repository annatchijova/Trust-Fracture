"""End-to-end Level 1 test: ingestion -> normalization -> real Relate store."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from trust_fracture.graph_store import GraphStore, GraphStoreError
from trust_fracture.loader import load_scenario_into_store
from trust_fracture.schema import NodeType


def test_load_scenario_file_into_real_store(tmp_path: Path) -> None:
    scenario_path = tmp_path / "scenario.json"
    scenario_path.write_text(
        json.dumps(
            {
                "nodes": [
                    {"type": "Agent", "id": "agent-1", "provenance": "test"},
                    {"type": "Tool", "id": "tool-1", "provenance": "test"},
                ],
                "relationships": [
                    {
                        "type": "INVOKES",
                        "id": "rel-1",
                        "source": "agent-1",
                        "target": "tool-1",
                        "epistemic_status": "derived",
                        "provenance": "test",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    db_path = tmp_path / "loaded.rl"
    with GraphStore(db_path) as store:
        graph = load_scenario_into_store(scenario_path, store)
        assert len(graph.nodes) == 2
        assert store.count_nodes(NodeType.AGENT) == 1
        assert store.count_nodes(NodeType.TOOL) == 1

    # Reopen in a new GraphStore instance -- the write actually persisted.
    with GraphStore(db_path, read_only=True) as reopened:
        assert reopened.count_nodes(NodeType.AGENT) == 1


def _write_scenario(path: Path, *, node_prefix: str, relationship_id: str) -> None:
    path.write_text(
        json.dumps(
            {
                "nodes": [
                    {"type": "Agent", "id": f"{node_prefix}-agent", "provenance": "test"},
                    {"type": "Tool", "id": f"{node_prefix}-tool", "provenance": "test"},
                ],
                "relationships": [
                    {
                        "type": "INVOKES",
                        "id": relationship_id,
                        "source": f"{node_prefix}-agent",
                        "target": f"{node_prefix}-tool",
                        "epistemic_status": "derived",
                        "provenance": "test",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


def test_loading_same_scenario_twice_leaves_database_unchanged(tmp_path: Path) -> None:
    scenario_path = tmp_path / "scenario.json"
    _write_scenario(scenario_path, node_prefix="agent", relationship_id="rel-1")

    with GraphStore(tmp_path / "loaded.rl") as store:
        load_scenario_into_store(scenario_path, store)

        with pytest.raises(GraphStoreError, match="node id 'agent-agent' already exists"):
            load_scenario_into_store(scenario_path, store)

        assert store.count_nodes(NodeType.AGENT) == 1
        assert store.count_nodes(NodeType.TOOL) == 1
        assert store._db.execute("MATCH ()-[r]->() RETURN count(r) AS n").single()["n"] == 1


def test_relationship_id_collision_is_rejected_before_nodes_are_written(
    tmp_path: Path,
) -> None:
    initial_path = tmp_path / "initial.json"
    second_path = tmp_path / "second.json"
    _write_scenario(initial_path, node_prefix="first", relationship_id="rel-shared")
    _write_scenario(second_path, node_prefix="second", relationship_id="rel-shared")

    with GraphStore(tmp_path / "loaded.rl") as store:
        load_scenario_into_store(initial_path, store)

        with pytest.raises(GraphStoreError, match="relationship id 'rel-shared' already exists"):
            load_scenario_into_store(second_path, store)

        assert store.get_node("second-agent") is None
        assert store.get_node("second-tool") is None
        assert store._db.execute("MATCH ()-[r]->() RETURN count(r) AS n").single()["n"] == 1


def test_late_node_failure_rolls_back_all_scenario_nodes(tmp_path: Path) -> None:
    scenario_path = tmp_path / "invalid-node-property.json"
    scenario_path.write_text(
        json.dumps(
            {
                "nodes": [
                    {"type": "Agent", "id": "agent-1", "provenance": "test"},
                    {
                        "type": "Tool",
                        "id": "tool-1",
                        "provenance": "test",
                        "properties": {"invalid-key": "rejected"},
                    },
                ],
                "relationships": [],
            }
        ),
        encoding="utf-8",
    )

    with GraphStore(tmp_path / "loaded.rl") as store:
        with pytest.raises(GraphStoreError, match="not a safe identifier"):
            load_scenario_into_store(scenario_path, store)

        assert store.count_nodes(NodeType.AGENT) == 0
        assert store.count_nodes(NodeType.TOOL) == 0
