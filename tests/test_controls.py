"""Level 5 control cuts over real persisted graphs, including bypasses."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from click.testing import CliRunner
import pytest

from trust_fracture.cli import main
from trust_fracture.controls import analyze_controls, compare_configurations
from trust_fracture.evidence import seal
from trust_fracture.graph_store import GraphStore, GraphStoreError
from trust_fracture.loader import load_scenario_into_store
from trust_fracture.schema import NodeType

FIXTURES = Path(__file__).with_name('fixtures')
VERIFIER = Path(__file__).resolve().parents[1] / 'scripts' / 'verify_finding.py'


@pytest.fixture
def databases(tmp_path: Path) -> tuple[Path, Path]:
    paths = (tmp_path / 'before.rl', tmp_path / 'after.rl')
    for path, variant in zip(paths, ('before', 'after')):
        with GraphStore(path) as store:
            load_scenario_into_store(FIXTURES / f'control_comparison_{variant}.json', store)
    return paths


def test_one_control_leaves_a_bypass_and_joint_cut_covers_both(databases: tuple[Path, Path]) -> None:
    with GraphStore(databases[0], read_only=True) as store:
        single = analyze_controls(store, 'source', 'target', control_ids=('control-main',), max_hops=4)
        joint = analyze_controls(store, 'source', 'target', control_ids=('control-bypass', 'control-main'), max_hops=4)
    assert single['baseline_path_count'] == 2
    assert single['interrupted_path_count'] == 1
    assert single['remaining_path_count'] == 1
    assert single['covers_all_bounded_paths'] is False
    assert joint['remaining_path_count'] == 0
    assert joint['interrupted_path_count'] == 2
    assert joint['covers_all_bounded_paths'] is True
    assert joint['status'] == 'WARN'
    assert joint['guarantee_level'] == 'structural_model_only'
    assert joint['control_bindings'][0]['control_id'] == 'control-bypass'


def test_shared_control_cuts_both_and_empty_baseline_is_not_a_demonstrated_cut(databases: tuple[Path, Path]) -> None:
    with GraphStore(databases[0], read_only=True) as store:
        shared = analyze_controls(store, 'source', 'target', control_ids=('control-shared',), max_hops=4)
        short = analyze_controls(store, 'source', 'target', control_ids=('control-shared',), max_hops=3)
    assert shared['interrupted_path_count'] == 2
    assert shared['covers_all_bounded_paths'] is True
    assert short['baseline_path_count'] == 0
    assert short['covers_all_bounded_paths'] is False


@pytest.mark.parametrize('property_value', [None, '', 1, True, 'missing-edge', 'governance'])
def test_invalid_control_binding_is_rejected(databases: tuple[Path, Path], property_value: object) -> None:
    with GraphStore(databases[0]) as store:
        properties = {} if property_value is None else {'interrupts_relationship_id': property_value}
        store.create_node(NodeType.CONTROL, 'invalid', properties, provenance='test')
        with pytest.raises(GraphStoreError, match='interrupts_relationship_id|propagation relationship'):
            analyze_controls(store, 'source', 'target', control_ids=('invalid',), max_hops=4)


@pytest.mark.parametrize('control_ids', [(), ('control-main', 'control-main'), ('source',), ('missing',)])
def test_invalid_selection_fails_closed(databases: tuple[Path, Path], control_ids: tuple[str, ...]) -> None:
    with GraphStore(databases[0], read_only=True) as store:
        with pytest.raises(GraphStoreError, match='control|Control'):
            analyze_controls(store, 'source', 'target', control_ids=control_ids, max_hops=4)


@pytest.mark.parametrize('max_hops', [True, 0, 21])
def test_invalid_bounds_rejected(databases: tuple[Path, Path], max_hops: int) -> None:
    with GraphStore(databases[0], read_only=True) as store:
        with pytest.raises(GraphStoreError, match='max_hops'):
            analyze_controls(store, 'source', 'target', control_ids=('control-main',), max_hops=max_hops)


def test_missing_endpoint_does_not_appear_protected(databases: tuple[Path, Path]) -> None:
    with GraphStore(databases[0], read_only=True) as store:
        with pytest.raises(GraphStoreError, match='missing'):
            analyze_controls(store, 'missing', 'target', control_ids=('control-main',), max_hops=4)


def test_actual_after_snapshot_is_checked_against_the_candidate_cut(databases: tuple[Path, Path]) -> None:
    with GraphStore(databases[0], read_only=True) as before, GraphStore(databases[1], read_only=True) as after:
        partial = compare_configurations(before, after, source_id='source', target_id='target', actor_id='tool', operation_id='operation', control_ids=('control-main',), comparison_id='partial', max_hops=4)
        joint = compare_configurations(before, after, source_id='source', target_id='target', actor_id='tool', operation_id='operation', control_ids=('control-main', 'control-bypass'), comparison_id='joint', max_hops=4)
    assert partial['model_prediction_matches_after'] is False
    assert joint['model_prediction_matches_after'] is True
    assert len(joint['removed_paths']) == 2
    assert joint['added_paths'] == []
    assert joint['persisting_paths'] == []
    assert joint['before']['payload']['finding']['epistemic_state'] == 'POTENTIAL_PATH'
    assert joint['after']['payload']['finding']['epistemic_state'] == 'INSUFFICIENT_EVIDENCE'
    assert joint['status'] == 'WARN'
    assert any('caus' in limitation for limitation in joint['limitations'])


def test_persisting_paths_are_not_reported_removed(databases: tuple[Path, Path]) -> None:
    with GraphStore(databases[0], read_only=True) as before:
        result = compare_configurations(before, before, source_id='source', target_id='target', actor_id='tool', operation_id='operation', control_ids=('control-main',), comparison_id='unchanged', max_hops=4)
    assert len(result['persisting_paths']) == 2
    assert result['removed_paths'] == []
    assert result['model_prediction_matches_after'] is False


def test_report_digest_is_stable_under_control_order(databases: tuple[Path, Path]) -> None:
    with GraphStore(databases[0], read_only=True) as before, GraphStore(databases[1], read_only=True) as after:
        payloads = [compare_configurations(before, after, source_id='source', target_id='target', actor_id='tool', operation_id='operation', control_ids=ids, comparison_id='stable', max_hops=4) for ids in (('control-main', 'control-bypass'), ('control-bypass', 'control-main'))]
    assert seal(payloads[0], sealed_at='a').digest == seal(payloads[1], sealed_at='b').digest
    assert 'sealed_at' not in payloads[0]['before']
    assert 'sealed_at' not in payloads[0]['after']


def test_cli_comparison_and_nested_snapshots_verify_independently(databases: tuple[Path, Path], tmp_path: Path) -> None:
    destination = tmp_path / 'comparison.json'
    result = CliRunner().invoke(main, ['compare-configurations', '--before', str(databases[0]), '--after', str(databases[1]), '--source', 'source', '--target', 'target', '--actor', 'tool', '--operation', 'operation', '--control', 'control-main', '--control', 'control-bypass', '--comparison-id', 'example', '--max-hops', '4', '--out', str(destination)])
    assert result.exit_code == 0, (result.output, result.exception)
    report = json.loads(destination.read_text())
    for name, envelope in [('comparison', report), ('before', report['payload']['before']), ('after', report['payload']['after'])]:
        path = tmp_path / f'verify-{name}.json'
        path.write_text(json.dumps(envelope))
        verified = subprocess.run([sys.executable, '-I', '-S', str(VERIFIER), str(path)], text=True, capture_output=True)
        assert verified.returncode == 0, verified.stderr
    report['payload']['model_prediction_matches_after'] = False
    destination.write_text(json.dumps(report))
    rejected = subprocess.run([sys.executable, '-I', '-S', str(VERIFIER), str(destination)], text=True, capture_output=True)
    assert rejected.returncode == 1
    assert 'MISMATCH' in rejected.stderr


@pytest.mark.parametrize('which', [0, 1])
@pytest.mark.parametrize('alias', ['direct', 'symlink', 'hardlink'])
def test_comparison_output_preserves_both_evidence_databases(databases: tuple[Path, Path], tmp_path: Path, which: int, alias: str) -> None:
    output = databases[which]
    if alias != 'direct':
        output = tmp_path / 'alias.json'
        if alias == 'symlink':
            output.symlink_to(databases[which])
        else:
            output.hardlink_to(databases[which])
    contents = [path.read_bytes() for path in databases]
    result = CliRunner().invoke(main, ['compare-configurations', '--before', str(databases[0]), '--after', str(databases[1]), '--source', 'source', '--target', 'target', '--actor', 'tool', '--operation', 'operation', '--control', 'control-main', '--comparison-id', 'alias', '--max-hops', '4', '--out', str(output)])
    assert result.exit_code == 1
    assert 'output must differ' in result.output
    assert [path.read_bytes() for path in databases] == contents
