"""Level 7: the local read-only HTML viewer.

Real Relate files under tmp_path, a real server on an ephemeral port, real
HTTP requests -- no mocking of GraphStore/relate except for the one
storage-locked scenario, following this project's existing test
conventions (tests/test_report.py, tests/test_control_cli.py)."""

from __future__ import annotations

import threading
import urllib.error
import urllib.request
from http.server import HTTPServer
from pathlib import Path
from typing import Iterator

import pytest
from click.testing import CliRunner

from trust_fracture import web
from trust_fracture.cli import main
from trust_fracture.evidence import seal
from trust_fracture.findings import build_snapshot_payload
from trust_fracture.graph_store import GraphStore
from trust_fracture.query import find_bounded_paths
from trust_fracture.report import render_report
from trust_fracture.schema import EpistemicStatus, NodeType, RelationshipType


def _build_scenario(store: GraphStore) -> None:
    store.create_node(NodeType.DATA_SOURCE, "doc-1", provenance="t")
    store.create_node(NodeType.AGENT, "agent-1", provenance="t")
    store.create_node(NodeType.OPERATION, "op-1", provenance="t")
    store.create_node(NodeType.RESOURCE, "res-1", provenance="t")
    store.create_relationship(
        RelationshipType.READS, "agent-1", "doc-1",
        relationship_id="r1", epistemic_status=EpistemicStatus.FACT, provenance="t",
    )
    store.create_relationship(
        RelationshipType.INVOKES, "agent-1", "op-1",
        relationship_id="r2", epistemic_status=EpistemicStatus.DERIVED, provenance="t",
    )
    store.create_relationship(
        RelationshipType.TARGETS, "op-1", "res-1",
        relationship_id="r3", epistemic_status=EpistemicStatus.FACT, provenance="t",
    )


def _database(tmp_path: Path) -> Path:
    database = tmp_path / "viewer.rl"
    with GraphStore(database) as store:
        _build_scenario(store)
    return database


@pytest.fixture
def running_server(tmp_path: Path) -> Iterator[tuple[HTTPServer, Path, str]]:
    database = _database(tmp_path)
    server = web.make_server(str(database), port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield server, database, base_url
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _get(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def test_index_lists_node_counts(running_server: tuple[HTTPServer, Path, str]) -> None:
    _, _, base_url = running_server
    status, body = _get(base_url + "/")
    assert status == 200
    assert "DataSource: 1" in body
    assert "Agent: 1" in body
    assert "read-only viewer" in body


def test_investigate_lists_paths_and_boundary_crossings(
    running_server: tuple[HTTPServer, Path, str],
) -> None:
    _, _, base_url = running_server
    status, body = _get(base_url + "/investigate?source=doc-1&target=res-1")
    assert status == 200
    assert "paths found: 1" in body
    assert "content-vs-execution-context" in body
    assert "tool-vs-protected-resource" in body


def test_authority_reports_missing_permission(
    running_server: tuple[HTTPServer, Path, str],
) -> None:
    _, _, base_url = running_server
    status, body = _get(base_url + "/authority?actor=agent-1&operation=op-1")
    assert status == 200
    assert "Authority assessment" in body


def test_seal_and_view_matches_render_report_byte_for_byte(
    running_server: tuple[HTTPServer, Path, str],
) -> None:
    server, database, base_url = running_server
    status, body = _get(
        base_url + "/seal-and-view?source=doc-1&target=res-1&actor=agent-1"
        "&operation=op-1&finding_id=web-test"
    )
    assert status == 200

    with GraphStore(database, read_only=True) as store:
        result = find_bounded_paths(store, "doc-1", "res-1")
        payload = build_snapshot_payload(
            store, result, actor_id="agent-1", operation_id="op-1", finding_id="web-test",
            analysis_schema_version=web.SNAPSHOT_SCHEMA_VERSION,
            analysis_rule_version=web.SNAPSHOT_RULE_VERSION,
        )
    sealed = seal(payload, sealed_at="2026-12-01T00:00:00Z")
    expected = render_report(sealed.to_json_dict())
    assert body == expected


def test_missing_parameters_return_a_clean_400(
    running_server: tuple[HTTPServer, Path, str],
) -> None:
    _, _, base_url = running_server
    status, body = _get(base_url + "/investigate?source=doc-1")
    assert status == 400
    assert "missing required parameter" in body
    assert "Traceback" not in body


def test_unknown_route_returns_404(running_server: tuple[HTTPServer, Path, str]) -> None:
    _, _, base_url = running_server
    status, _ = _get(base_url + "/nope")
    assert status == 404


def test_hostile_ids_are_escaped(running_server: tuple[HTTPServer, Path, str]) -> None:
    _, _, base_url = running_server
    status, body = _get(
        base_url + "/investigate?source=%3Cscript%3Ealert(1)%3C/script%3E&target=res-1"
    )
    assert status == 200
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body


def test_make_server_refuses_non_loopback_without_the_flag(tmp_path: Path) -> None:
    database = _database(tmp_path)
    with pytest.raises(web.WebViewerError):
        web.make_server(str(database), host="0.0.0.0", port=0)


def test_make_server_allows_non_loopback_with_the_flag(tmp_path: Path) -> None:
    database = _database(tmp_path)
    server = web.make_server(str(database), host="0.0.0.0", port=0, allow_non_loopback=True)
    server.server_close()


def test_storage_locked_during_a_request_returns_a_clean_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import relate

    database = _database(tmp_path)
    server = web.make_server(str(database), port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"

    real_connect = relate.connect

    def _fail_once(*args: object, **kwargs: object) -> object:
        monkeypatch.setattr(relate, "connect", real_connect)
        raise relate.OperationalError("storage error: locked by a concurrent writer")

    monkeypatch.setattr(relate, "connect", _fail_once)
    try:
        status, body = _get(base_url + "/")
        assert status == 503
        assert "Traceback" not in body
        assert "locked" in body
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_cli_serve_refuses_non_loopback_without_the_flag(tmp_path: Path) -> None:
    database = _database(tmp_path)
    result = CliRunner().invoke(
        main, ["serve", "--database", str(database), "--host", "0.0.0.0", "--port", "0"]
    )
    assert result.exit_code == 1
    assert "not a loopback address" in result.output
