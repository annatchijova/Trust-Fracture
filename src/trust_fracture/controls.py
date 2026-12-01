"""Explicit structural interventions and snapshot comparisons (ADR-002).

All valid reports are WARN / structural_model_only. A control binding is a
proposal to remove an edge from the bounded undirected propagation model;
it never establishes runtime enforcement, policy compliance, or causality.
"""

from __future__ import annotations

from typing import Any

from trust_fracture.evidence import canonicalize, seal, verify_seal
from trust_fracture.findings import build_finding
from trust_fracture.graph_store import GraphStore, GraphStoreError
from trust_fracture.query import DEFAULT_MAX_HOPS, PathFindingResult, find_bounded_paths
from trust_fracture.schema import PROPAGATION_RELATIONSHIP_TYPES, SCHEMA_VERSION, NodeType

ANALYSIS_SCHEMA_VERSION = "1"
ANALYSIS_RULE_VERSION = "structural-edge-cut-v1"
MAX_CONTROLS = 100
MAX_PATHS = 1000

_LIMITATIONS = [
    "control bindings describe hypothetical edge removal, not observed enforcement",
    "bounded undirected reachability is not proof of exploitability or protection",
    "no runtime control effectiveness or policy compliance is established",
    "path budgets bound returned data, not the database planner's execution time",
]


def _identifier(value: str, field: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise GraphStoreError(f"{field} must be a non-empty string")


def _node(store: GraphStore, node_id: str) -> dict[str, Any]:
    _identifier(node_id, 'node ID')
    record = store.get_node_record(node_id)
    if len(record['labels']) != 1 or record['labels'][0] not in {kind.value for kind in NodeType}:
        raise GraphStoreError(f"node {node_id!r} must have one supported node type")
    properties = record['properties']
    if properties.get('schema_version') != SCHEMA_VERSION:
        raise GraphStoreError(f"node {node_id!r} has an unsupported schema_version")
    if not isinstance(properties.get('provenance'), str) or not properties['provenance']:
        raise GraphStoreError(f"node {node_id!r} requires provenance")
    return record


def _bindings(store: GraphStore, control_ids: tuple[str, ...]) -> list[dict[str, Any]]:
    if not 1 <= len(control_ids) <= MAX_CONTROLS:
        raise GraphStoreError(f"select between 1 and {MAX_CONTROLS} controls")
    for control_id in control_ids:
        _identifier(control_id, 'control ID')
    if len(set(control_ids)) != len(control_ids):
        raise GraphStoreError('duplicate control selections are not allowed')
    bindings = []
    for control_id in sorted(control_ids):
        try:
            control = _node(store, control_id)
        except GraphStoreError as exc:
            raise GraphStoreError(f"Control {control_id!r}: {exc}") from exc
        if control['labels'] != [NodeType.CONTROL.value]:
            raise GraphStoreError(f"{control_id!r} must be a Control node")
        relationship_id = control['properties'].get('interrupts_relationship_id')
        _identifier(relationship_id, f"Control {control_id!r} interrupts_relationship_id")
        edge = store.get_relationship_record(relationship_id)
        if edge['type'] not in PROPAGATION_RELATIONSHIP_TYPES:
            raise GraphStoreError(f"{relationship_id!r} must be a propagation relationship")
        if edge['properties'].get('schema_version') != SCHEMA_VERSION:
            raise GraphStoreError(f"relationship {relationship_id!r} has an unsupported schema_version")
        for endpoint in (edge['source_id'], edge['target_id']):
            _node(store, endpoint)
        bindings.append({
            'control_id': control_id,
            'control_provenance': control['properties']['provenance'],
            'interrupts_relationship_id': relationship_id,
            'relationship': edge,
        })
    return bindings


def _paths(store: GraphStore, source_id: str, target_id: str, max_hops: int) -> PathFindingResult:
    if type(max_hops) is not int or not 1 <= max_hops <= GraphStore.MAX_ALLOWED_HOPS:
        raise GraphStoreError(f"max_hops must be an integer between 1 and {GraphStore.MAX_ALLOWED_HOPS}")
    _node(store, source_id)
    _node(store, target_id)
    if source_id == target_id:
        raise GraphStoreError('source and target must be distinct nodes')
    result = find_bounded_paths(store, source_id, target_id, max_hops=max_hops, max_paths=MAX_PATHS)
    # Legacy corruption must not make an ambiguous ID a valid cut reference.
    checked_edges: set[str] = set()
    checked_nodes: set[str] = set()
    for path in result.paths:
        for node in path.nodes:
            if node.node_id not in checked_nodes:
                record = _node(store, node.node_id)
                if record['labels'] != [node.node_type.value]:
                    raise GraphStoreError(f"node type mismatch for {node.node_id!r}")
                checked_nodes.add(node.node_id)
        for edge in path.edges:
            if edge.relationship_id not in checked_edges:
                record = store.get_relationship_record(edge.relationship_id)
                if (record['type'] != edge.rel_type.value or
                        {record['source_id'], record['target_id']} != {edge.source_id, edge.target_id} or
                        record['properties'].get('schema_version') != SCHEMA_VERSION):
                    raise GraphStoreError(f"relationship mismatch for {edge.relationship_id!r}")
                checked_edges.add(edge.relationship_id)
    return result


def _path_records(result: PathFindingResult) -> list[dict[str, Any]]:
    records = {}
    for path in result.paths:
        record = {
            'nodes': [{'id': node.node_id, 'type': node.node_type.value} for node in path.nodes],
            'edges': [{
                'id': edge.relationship_id, 'type': edge.rel_type.value,
                'source_id': edge.source_id, 'target_id': edge.target_id,
                'epistemic_status': edge.epistemic_status.value, 'provenance': edge.provenance,
            } for edge in path.edges],
        }
        records[canonicalize(record)] = record
    return [records[key] for key in sorted(records)]


def _topology_key(path: dict[str, Any]) -> bytes:
    return canonicalize({
        'nodes': path['nodes'],
        'edges': [{key: edge[key] for key in ('id', 'type', 'source_id', 'target_id')} for edge in path['edges']],
    })


def _analysis(result: PathFindingResult, bindings: list[dict[str, Any]]) -> dict[str, Any]:
    paths = _path_records(result)
    removed_ids = {binding['interrupts_relationship_id'] for binding in bindings}
    interrupted = [path for path in paths if any(edge['id'] in removed_ids for edge in path['edges'])]
    remaining = [path for path in paths if not any(edge['id'] in removed_ids for edge in path['edges'])]
    return {
        'artifact_type': 'control_analysis',
        'analysis_schema_version': ANALYSIS_SCHEMA_VERSION,
        'analysis_rule_version': ANALYSIS_RULE_VERSION,
        'status': 'WARN', 'guarantee_level': 'structural_model_only',
        'source_id': result.source_id, 'target_id': result.target_id,
        'max_hops': result.max_hops, 'max_paths': MAX_PATHS,
        'control_bindings': bindings,
        'baseline_path_count': len(paths),
        'interrupted_path_count': len(interrupted),
        'remaining_path_count': len(remaining),
        'covers_all_bounded_paths': bool(paths) and not remaining,
        'interrupted_paths': interrupted, 'remaining_paths': remaining,
        'control_coverage': [{
            'control_id': binding['control_id'],
            'path_count': sum(any(edge['id'] == binding['interrupts_relationship_id'] for edge in path['edges']) for path in paths),
        } for binding in bindings],
        'limitations': list(_LIMITATIONS),
    }


def analyze_controls(
    store: GraphStore, source_id: str, target_id: str, *, control_ids: tuple[str, ...],
    max_hops: int = DEFAULT_MAX_HOPS,
) -> dict[str, Any]:
    """Evaluate selected persisted bindings without applying them to the graph."""
    bindings = _bindings(store, control_ids)
    return _analysis(_paths(store, source_id, target_id, max_hops), bindings)


def _snapshot(
    store: GraphStore, result: PathFindingResult, *, actor_id: str, operation_id: str, finding_id: str,
) -> dict[str, Any]:
    finding = build_finding(store, result, actor_id=actor_id, operation_id=operation_id, finding_id=finding_id)
    payload = {
        'artifact_type': 'investigation_snapshot',
        'analysis_schema_version': ANALYSIS_SCHEMA_VERSION,
        'analysis_rule_version': ANALYSIS_RULE_VERSION,
        'finding': finding.to_payload(), 'paths': _path_records(result),
    }
    sealed = seal(payload, sealed_at='')
    if not verify_seal(sealed):
        raise GraphStoreError('snapshot seal failed verification')
    # ADR-002: nested timestamps would enter the outer seal; omit them.
    return {'canonicalize_version': sealed.canonicalize_version, 'payload': sealed.payload, 'digest': sealed.digest}


def compare_configurations(
    before: GraphStore, after: GraphStore, *, source_id: str, target_id: str,
    actor_id: str, operation_id: str, control_ids: tuple[str, ...], comparison_id: str,
    max_hops: int = DEFAULT_MAX_HOPS,
) -> dict[str, Any]:
    """Compare independently queried snapshots; never infer control causality.

    Entity/relationship IDs must be stable across inputs. Topology identity
    excludes provenance and epistemic status; both remain in sealed evidence.
    """
    _identifier(comparison_id, 'comparison_id')
    for node_id in (source_id, target_id, actor_id, operation_id):
        left, right = _node(before, node_id), _node(after, node_id)
        if left['labels'] != right['labels']:
            raise GraphStoreError(f"node {node_id!r} changes type between configurations")
        if node_id == actor_id and left['labels'][0] not in (NodeType.AGENT.value, NodeType.TOOL.value):
            raise GraphStoreError('actor must be an Agent or Tool')
        if node_id == operation_id and left['labels'] != [NodeType.OPERATION.value]:
            raise GraphStoreError('operation must be an Operation')
    bindings = _bindings(before, control_ids)
    before_result = _paths(before, source_id, target_id, max_hops)
    after_result = _paths(after, source_id, target_id, max_hops)
    analysis = _analysis(before_result, bindings)
    old = {_topology_key(path): path for path in _path_records(before_result)}
    new = {_topology_key(path): path for path in _path_records(after_result)}
    predicted = {_topology_key(path) for path in analysis['remaining_paths']}
    persisting = sorted(old.keys() & new.keys())
    return {
        'artifact_type': 'configuration_comparison',
        'analysis_schema_version': ANALYSIS_SCHEMA_VERSION,
        'analysis_rule_version': ANALYSIS_RULE_VERSION,
        'comparison_id': comparison_id,
        'status': 'WARN', 'guarantee_level': 'structural_model_only',
        'control_analysis': analysis,
        'before': _snapshot(before, before_result, actor_id=actor_id, operation_id=operation_id, finding_id=f'{comparison_id}:before'),
        'after': _snapshot(after, after_result, actor_id=actor_id, operation_id=operation_id, finding_id=f'{comparison_id}:after'),
        'removed_paths': [old[key] for key in sorted(old.keys() - new.keys())],
        'added_paths': [new[key] for key in sorted(new.keys() - old.keys())],
        'persisting_paths': [new[key] for key in persisting],
        'persisting_paths_with_changed_evidence': [
            {'before': old[key], 'after': new[key]} for key in persisting if old[key] != new[key]
        ],
        'model_prediction_matches_after': set(new) == predicted,
        'limitations': list(_LIMITATIONS) + [
            'matching topology changes do not establish that the selected controls caused them',
            'stable entity and relationship IDs across configurations are an input assumption',
            'comparison covers bounded propagation paths, not all configuration or policy changes',
            'nested seals are digest checks, not independent authentication of evidence provenance',
        ],
    }
