"""Exercise the actual Level 5 path ceiling without returning partial results."""

from pathlib import Path

import pytest

from trust_fracture.controls import analyze_controls
from trust_fracture.graph_store import GraphStore, GraphStoreError
from trust_fracture.schema import EpistemicStatus, NodeType, RelationshipType


def test_one_thousand_paths_are_complete_and_one_extra_fails(tmp_path: Path) -> None:
    with GraphStore(tmp_path / 'budget.rl') as store:
        store.create_node(NodeType.DATA_SOURCE, 'source', provenance='budget-test')
        store.create_node(NodeType.AGENT, 'target', provenance='budget-test')
        store.create_node(NodeType.CONTROL, 'control', {'interrupts_relationship_id': 'parallel-read-0'}, provenance='budget-test')
        with store.transaction():
            for index in range(1000):
                store.create_relationship(
                    RelationshipType.READS, 'target', 'source',
                    relationship_id=f'parallel-read-{index}',
                    epistemic_status=EpistemicStatus.FACT, provenance='budget-test',
                )
        result = analyze_controls(store, 'source', 'target', control_ids=('control',), max_hops=1)
        assert result['baseline_path_count'] == 1000
        assert result['interrupted_path_count'] == 1
        assert result['remaining_path_count'] == 999
        store.create_relationship(
            RelationshipType.READS, 'target', 'source', relationship_id='one-too-many',
            epistemic_status=EpistemicStatus.FACT, provenance='budget-test',
        )
        with pytest.raises(GraphStoreError, match=r'path budget exceeded \(1000\)'):
            analyze_controls(store, 'source', 'target', control_ids=('control',), max_hops=1)
