"""Level 1 persistence tests.

These run against a real Relate database (no mock), per CLAUDE.md's
verification-first discipline and the mega-prompt's requirement that
integration tests exercise Relate for real: persistence, recovery, and
referential consistency after a close/reopen.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from trust_fracture.graph_store import GraphStore, GraphStoreError
from trust_fracture.schema import EpistemicStatus, NodeType, RelationshipType


def test_node_and_relationship_survive_close_and_reopen(tmp_path: Path) -> None:
    db_path = tmp_path / "level1.rl"

    with GraphStore(db_path) as store:
        store.create_node(NodeType.AGENT, "agent-1", provenance="unit-test")
        store.create_node(NodeType.TOOL, "tool-1", provenance="unit-test")
        store.create_relationship(
            RelationshipType.INVOKES,
            "agent-1",
            "tool-1",
            relationship_id="rel-1",
            epistemic_status=EpistemicStatus.DERIVED,
            provenance="unit-test",
        )

    # A fresh GraphStore instance, as a stand-in for a fresh process: the
    # first store object above is fully closed (its __exit__ already ran)
    # before this one opens the same path.
    with GraphStore(db_path) as reopened:
        assert reopened.count_nodes(NodeType.AGENT) == 1
        assert reopened.count_nodes(NodeType.TOOL) == 1
        node = reopened.get_node("agent-1")
        assert node is not None
        assert node["id"] == "agent-1"
        assert node["provenance"] == "unit-test"
        assert node["schema_version"] == "1"


def test_get_node_returns_none_for_missing_id(tmp_path: Path) -> None:
    with GraphStore(tmp_path / "level1.rl") as store:
        assert store.get_node("does-not-exist") is None


def test_create_node_rejects_unsafe_property_key(tmp_path: Path) -> None:
    """Regression for the Level 1 red-team finding: a crafted property key
    could splice arbitrary Cypher into create_node's query text and delete
    an unrelated node. The attack must now be rejected before any write."""
    with GraphStore(tmp_path / "level1.rl") as store:
        store.create_node(NodeType.AGENT, "victim", provenance="setup")

        malicious_key = "a:1}) MATCH (v:Agent {id:'victim'}) DETACH DELETE v //"
        with pytest.raises(GraphStoreError):
            store.create_node(
                NodeType.AGENT,
                "attacker-node",
                {malicious_key: "payload"},
                provenance="attacker-controlled scenario file",
            )

        assert store.count_nodes(NodeType.AGENT) == 1
        assert store.get_node("victim") is not None


def test_create_node_rejects_reserved_property_keys(tmp_path: Path) -> None:
    """Regression for the Level 1 red-team finding: a scenario-supplied
    'provenance' or 'schema_version' property used to silently win a
    dict-merge against the trusted, caller-supplied value."""
    with GraphStore(tmp_path / "level1.rl") as store:
        with pytest.raises(GraphStoreError):
            store.create_node(
                NodeType.AGENT,
                "agent-1",
                {"provenance": "forged-by-scenario-author"},
                provenance="legit-ingestion-provenance",
            )
        with pytest.raises(GraphStoreError):
            store.create_node(
                NodeType.AGENT,
                "agent-2",
                {"schema_version": "999-forged"},
                provenance="legit-ingestion-provenance",
            )


def test_create_node_rejects_duplicate_global_id(tmp_path: Path) -> None:
    with GraphStore(tmp_path / "level1.rl") as store:
        store.create_node(NodeType.AGENT, "shared-id", provenance="unit-test")

        with pytest.raises(GraphStoreError, match="node id 'shared-id' already exists"):
            store.create_node(NodeType.RESOURCE, "shared-id", provenance="unit-test")

        assert store.count_nodes(NodeType.AGENT) == 1
        assert store.count_nodes(NodeType.RESOURCE) == 0


def test_create_relationship_rejects_ambiguous_duplicate_id(tmp_path: Path) -> None:
    """Regression for the Level 2 red-team finding: MATCH (a {id: $sid}),
    (b {id: $tid}) used to resolve ambiguously when two nodes of
    different types shared an id, and CREATE ran once per match --
    silently writing one relationship per collision."""
    with GraphStore(tmp_path / "level1.rl") as store:
        store.create_node(NodeType.AGENT, "shared-id", provenance="unit-test")
        store._db.execute(
            "CREATE (n:Resource {id: $id, provenance: $provenance})",
            {"id": "shared-id", "provenance": "corrupt-test-fixture"},
        )
        store.create_node(NodeType.OPERATION, "op-1", provenance="unit-test")

        with pytest.raises(GraphStoreError):
            store.create_relationship(
                RelationshipType.TARGETS,
                "op-1",
                "shared-id",
                relationship_id="r1",
                epistemic_status=EpistemicStatus.FACT,
                provenance="unit-test",
            )

        rows = list(store._db.execute("MATCH ()-[r:TARGETS]->() RETURN r"))
        assert len(rows) == 0


def test_create_relationship_rejects_duplicate_global_id(tmp_path: Path) -> None:
    with GraphStore(tmp_path / "level1.rl") as store:
        store.create_node(NodeType.AGENT, "agent-1", provenance="unit-test")
        store.create_node(NodeType.TOOL, "tool-1", provenance="unit-test")
        store.create_node(NodeType.RESOURCE, "resource-1", provenance="unit-test")
        store.create_relationship(
            RelationshipType.INVOKES,
            "agent-1",
            "tool-1",
            relationship_id="shared-rel-id",
            epistemic_status=EpistemicStatus.FACT,
            provenance="unit-test",
        )

        with pytest.raises(
            GraphStoreError,
            match="relationship id 'shared-rel-id' already exists",
        ):
            store.create_relationship(
                RelationshipType.TARGETS,
                "tool-1",
                "resource-1",
                relationship_id="shared-rel-id",
                epistemic_status=EpistemicStatus.FACT,
                provenance="unit-test",
            )

        rows = list(store._db.execute("MATCH ()-[r]->() RETURN r"))
        assert len(rows) == 1


def test_create_relationship_rejects_nonexistent_node(tmp_path: Path) -> None:
    with GraphStore(tmp_path / "level1.rl") as store:
        store.create_node(NodeType.AGENT, "agent-1", provenance="unit-test")
        with pytest.raises(GraphStoreError):
            store.create_relationship(
                RelationshipType.INVOKES,
                "agent-1",
                "does-not-exist",
                relationship_id="r1",
                epistemic_status=EpistemicStatus.FACT,
                provenance="unit-test",
            )


def test_observed_in_requires_fact_and_observed_at(tmp_path: Path) -> None:
    with GraphStore(tmp_path / "level1.rl") as store:
        store.create_node(NodeType.TRACE_EVENT, "trace-1", provenance="unit-test")
        store.create_node(NodeType.AGENT, "agent-1", provenance="unit-test")

        with pytest.raises(GraphStoreError):
            store.create_relationship(
                RelationshipType.OBSERVED_IN,
                "agent-1",
                "trace-1",
                relationship_id="rel-bad",
                epistemic_status=EpistemicStatus.REQUIRES_INFERENCE,
                provenance="unit-test",
            )

        # Does not raise: FACT + a concrete observed_at satisfies the rule.
        store.create_relationship(
            RelationshipType.OBSERVED_IN,
            "agent-1",
            "trace-1",
            relationship_id="rel-good",
            epistemic_status=EpistemicStatus.FACT,
            provenance="unit-test",
            observed_at="2026-11-21T00:00:00Z",
        )
