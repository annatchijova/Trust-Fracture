"""Adversarial checks for bounded, unambiguous structural comparisons."""

from __future__ import annotations

from pathlib import Path

import pytest

from trust_fracture.controls import analyze_controls, compare_configurations
from trust_fracture.graph_store import GraphStore, GraphStoreError
from trust_fracture.loader import load_scenario_into_store
from trust_fracture.query import find_bounded_paths
from trust_fracture.schema import EpistemicStatus, NodeType, RelationshipType

FIXTURE = Path(__file__).with_name('fixtures') / 'control_comparison_before.json'


@pytest.fixture
def databases(tmp_path: Path) -> tuple[Path, Path]:
    paths = (tmp_path / 'before.rl', tmp_path / 'after.rl')
    for path in paths:
        with GraphStore(path) as store:
            load_scenario_into_store(FIXTURE, store)
    return paths


def test_path_limit_fails_instead_of_returning_a_partial_cut(databases: tuple[Path, Path]) -> None:
    with GraphStore(databases[0], read_only=True) as store:
        with pytest.raises(GraphStoreError, match='path budget exceeded'):
            find_bounded_paths(store, 'source', 'target', max_hops=4, max_paths=1)
        assert len(find_bounded_paths(store, 'source', 'target', max_hops=4, max_paths=2).paths) == 2
        for bound in (True, 0, 1001):
            with pytest.raises(GraphStoreError, match='max_paths'):
                find_bounded_paths(store, 'source', 'target', max_hops=4, max_paths=bound)


@pytest.mark.parametrize('count', [100, 101])
def test_control_selection_has_a_hard_ceiling(databases: tuple[Path, Path], count: int) -> None:
    with GraphStore(databases[0]) as store:
        ids = tuple(f'cut-{index}' for index in range(count))
        for control_id in ids:
            store.create_node(NodeType.CONTROL, control_id, {'interrupts_relationship_id': 'target-edge'}, provenance='test')
        if count == 101:
            with pytest.raises(GraphStoreError, match='between 1 and 100 controls'):
                analyze_controls(store, 'source', 'target', control_ids=ids, max_hops=4)
        else:
            result = analyze_controls(store, 'source', 'target', control_ids=ids, max_hops=4)
            assert result['interrupted_path_count'] == 2
            assert len(result['control_bindings']) == 100


@pytest.mark.parametrize('duplicate', ['source', 'control-main', 'target-edge'])
def test_legacy_ambiguous_ids_fail_closed(databases: tuple[Path, Path], duplicate: str) -> None:
    with GraphStore(databases[0]) as store:
        # Deliberately simulate corruption predating the public uniqueness guards.
        if duplicate == 'target-edge':
            store._db.execute("MATCH (a {id: 'operation'}), (b {id: 'target'}) CREATE (a)-[:TARGETS {id: 'target-edge', epistemic_status: 'fact', provenance: 'legacy', schema_version: '1'}]->(b)")
        else:
            store._db.execute('CREATE (:Control {id: $id})', {'id': duplicate})
        with pytest.raises(GraphStoreError, match='must exist exactly once'):
            analyze_controls(store, 'source', 'target', control_ids=('control-main',), max_hops=4)


def test_new_route_is_reported_as_added_even_if_the_cut_predicts_none(databases: tuple[Path, Path]) -> None:
    with GraphStore(databases[1]) as after:
        after.create_relationship(RelationshipType.READS, 'tool', 'source', relationship_id='shortcut', epistemic_status=EpistemicStatus.FACT, provenance='changed-config')
    with GraphStore(databases[0], read_only=True) as before, GraphStore(databases[1], read_only=True) as after:
        result = compare_configurations(before, after, source_id='source', target_id='target', actor_id='tool', operation_id='operation', control_ids=('control-shared',), comparison_id='added', max_hops=4)
    assert len(result['added_paths']) == 1
    assert result['added_paths'][0]['edges'][0]['id'] == 'shortcut'
    assert len(result['persisting_paths']) == 2
    assert result['removed_paths'] == []
    assert result['model_prediction_matches_after'] is False


def test_metadata_change_is_recorded_without_becoming_a_topology_removal(databases: tuple[Path, Path]) -> None:
    with GraphStore(databases[1]) as after:
        after._db.execute("MATCH ()-[r]->() WHERE r.id = 'read-main' SET r.provenance = 'new-provenance'")
    with GraphStore(databases[0], read_only=True) as before, GraphStore(databases[1], read_only=True) as after:
        result = compare_configurations(before, after, source_id='source', target_id='target', actor_id='tool', operation_id='operation', control_ids=('control-main',), comparison_id='metadata', max_hops=4)
    assert len(result['persisting_paths']) == 2
    assert len(result['persisting_paths_with_changed_evidence']) == 1
    assert result['removed_paths'] == []
    assert result['added_paths'] == []
    assert result['before']['digest'] != result['after']['digest']


@pytest.mark.parametrize(('actor', 'operation', 'error'), [('source', 'operation', 'actor must be'), ('tool', 'target', 'operation must be'), ('tool', 'missing-operation', 'exactly once')])
def test_comparison_rejects_invalid_authority_entities(databases: tuple[Path, Path], actor: str, operation: str, error: str) -> None:
    with GraphStore(databases[0], read_only=True) as before, GraphStore(databases[1], read_only=True) as after:
        with pytest.raises(GraphStoreError, match=error):
            compare_configurations(before, after, source_id='source', target_id='target', actor_id=actor, operation_id=operation, control_ids=('control-main',), comparison_id='invalid', max_hops=4)


def test_unrelated_control_has_zero_route_coverage(databases: tuple[Path, Path]) -> None:
    with GraphStore(databases[0]) as store:
        for ident in ('isolated-a', 'isolated-b'):
            store.create_node(NodeType.TOOL, ident, provenance='test')
        store.create_relationship(RelationshipType.INVOKES, 'isolated-a', 'isolated-b', relationship_id='isolated-edge', epistemic_status=EpistemicStatus.DERIVED, provenance='test')
        store.create_node(NodeType.CONTROL, 'unrelated-control', {'interrupts_relationship_id': 'isolated-edge'}, provenance='test')
        result = analyze_controls(store, 'source', 'target', control_ids=('unrelated-control',), max_hops=4)
    assert result['control_coverage'] == [{'control_id': 'unrelated-control', 'path_count': 0}]
    assert result['interrupted_path_count'] == 0
    assert result['remaining_path_count'] == 2
    assert result['covers_all_bounded_paths'] is False
