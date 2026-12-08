"""Tests for the read-only HTML view of sealed reports."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from trust_fracture.cli import main
from trust_fracture.evidence import seal
from trust_fracture.report import render_report


FIXTURE = Path(__file__).with_name("fixtures") / "control_comparison_before.json"


def _sealed_report(tmp_path: Path) -> tuple[Path, Path]:
    database = tmp_path / "before.rl"
    report = tmp_path / "report.json"
    loaded = CliRunner().invoke(main, ["load", str(FIXTURE), "--database", str(database)])
    assert loaded.exit_code == 0, loaded.output
    analyzed = CliRunner().invoke(
        main,
        [
            "analyze-controls", "--database", str(database), "--source", "source",
            "--target", "target", "--control", "control-main", "--max-hops", "4",
            "--out", str(report),
        ],
    )
    assert analyzed.exit_code == 0, (analyzed.output, analyzed.exception)
    return database, report


def test_render_report_writes_a_self_contained_view_without_mutating_json(tmp_path: Path) -> None:
    database, report = _sealed_report(tmp_path)
    original = report.read_bytes()
    html_path = tmp_path / "report.html"
    rendered = CliRunner().invoke(main, ["render-report", str(report), "--out", str(html_path)])
    assert rendered.exit_code == 0, (rendered.output, rendered.exception)
    html = html_path.read_text(encoding="utf-8")
    assert "Trust Fracture" in html
    assert "Bounded graph view" in html
    assert "structural_model_only" in html
    assert "source" in html and "target" in html
    assert "<svg" in html
    assert report.read_bytes() == original
    assert database.exists()


def test_render_report_escapes_untrusted_ids(tmp_path: Path) -> None:
    payload = {
        "artifact_type": "control_analysis",
        "source_id": "<script>alert(1)</script>",
        "target_id": "target & other",
        "status": "WARN",
        "limitations": ["<b>data</b> is not proof"],
        "interrupted_paths": [{
            "nodes": [{"id": "<node>", "type": "DataSource"}], "edges": []
        }],
        "remaining_paths": [],
    }
    document = seal(payload, sealed_at="2026-12-01T00:00:00Z").to_json_dict()
    html = render_report(document)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "&lt;b&gt;data&lt;/b&gt;" in html


def test_render_report_rejects_tampered_payload(tmp_path: Path) -> None:
    _, report = _sealed_report(tmp_path)
    document = json.loads(report.read_text(encoding="utf-8"))
    document["payload"]["status"] = "PASS"
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(document), encoding="utf-8")
    result = CliRunner().invoke(main, ["render-report", str(tampered)])
    assert result.exit_code == 1
    assert "digest" in result.output


def test_render_report_refuses_to_overwrite_source_json(tmp_path: Path) -> None:
    _, report = _sealed_report(tmp_path)
    original = report.read_bytes()
    result = CliRunner().invoke(main, ["render-report", str(report), "--out", str(report)])
    assert result.exit_code == 1
    assert "must differ" in result.output
    assert report.read_bytes() == original


def test_render_report_rejects_duplicate_json_members(tmp_path: Path) -> None:
    _, report = _sealed_report(tmp_path)
    raw = report.read_text(encoding="utf-8")
    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text(raw.replace('"digest":', '"digest":"forged", "digest":', 1), encoding="utf-8")
    result = CliRunner().invoke(main, ["render-report", str(duplicate)])
    assert result.exit_code == 1
    assert "duplicate JSON object member" in result.output


def test_render_report_rejects_a_malformed_but_digest_valid_payload() -> None:
    document = seal(
        {"artifact_type": "control_analysis", "interrupted_paths": [{"nodes": [1]}], "remaining_paths": []},
        sealed_at="2026-12-01T00:00:00Z",
    ).to_json_dict()
    try:
        render_report(document)
    except ValueError as exc:
        assert "path node" in str(exc)
    else:
        raise AssertionError("malformed path payload was rendered")


def test_render_report_summarizes_configuration_changes() -> None:
    snapshot = seal(
        {"paths": [{"nodes": [{"id": "source", "type": "DataSource"}]}]},
        sealed_at="2026-12-01T00:00:00Z",
    ).to_json_dict()
    document = seal(
        {
            "artifact_type": "configuration_comparison",
            "status": "WARN",
            "guarantee_level": "structural_model_only",
            "source_id": "source",
            "target_id": "target",
            "before": snapshot,
            "removed_paths": [{}],
            "added_paths": [{}, {}],
            "persisting_paths": [],
            "model_prediction_matches_after": False,
            "limitations": [],
        },
        sealed_at="2026-12-01T00:00:00Z",
    ).to_json_dict()
    html = render_report(document)
    assert "Removed paths" in html
    assert "Added paths" in html
    assert "False" in html


def test_render_report_has_a_dark_mode_override() -> None:
    document = seal(
        {"artifact_type": "control_analysis", "interrupted_paths": [], "remaining_paths": []},
        sealed_at="2026-12-01T00:00:00Z",
    ).to_json_dict()
    html = render_report(document)
    assert "prefers-color-scheme: dark" in html
    assert "color-scheme: light dark" in html


def test_render_report_marks_boundary_crossing_edges_in_the_svg() -> None:
    crossing_payload = {
        "artifact_type": "control_analysis",
        "interrupted_paths": [],
        "remaining_paths": [{
            "nodes": [
                {"id": "doc-1", "type": "DataSource"},
                {"id": "agent-1", "type": "Agent"},
            ],
            "edges": [],
        }],
    }
    no_crossing_payload = {
        "artifact_type": "control_analysis",
        "interrupted_paths": [],
        "remaining_paths": [{
            "nodes": [
                {"id": "tool-1", "type": "Tool"},
                {"id": "op-1", "type": "Operation"},
            ],
            "edges": [],
        }],
    }
    crossing_html = render_report(seal(crossing_payload, sealed_at="2026-12-01T00:00:00Z").to_json_dict())
    no_crossing_html = render_report(seal(no_crossing_payload, sealed_at="2026-12-01T00:00:00Z").to_json_dict())
    assert 'class="edge boundary-edge"' in crossing_html
    assert "content-vs-execution-context" in crossing_html
    assert 'class="edge boundary-edge"' not in no_crossing_html


def test_render_report_renders_a_bare_investigation_snapshot() -> None:
    document = seal(
        {
            "artifact_type": "investigation_snapshot",
            "analysis_schema_version": "1",
            "analysis_rule_version": "bounded-path-snapshot-v1",
            "finding": {
                "finding_id": "f1",
                "source_id": "doc-1",
                "target_id": "op-1",
                "epistemic_state": "POTENTIAL_PATH",
                "limitations": ["no TraceEvent evidence was found backing this path end to end"],
            },
            "paths": [{
                "nodes": [
                    {"id": "doc-1", "type": "DataSource"},
                    {"id": "op-1", "type": "Operation"},
                ],
                "edges": [],
            }],
        },
        sealed_at="2026-12-01T00:00:00Z",
    ).to_json_dict()
    html = render_report(document)
    assert "POTENTIAL_PATH" in html
    assert "doc-1" in html and "op-1" in html
    assert "no TraceEvent evidence" in html
    assert "not recorded" in html


def test_render_report_rejects_a_malformed_control_analysis() -> None:
    document = seal(
        {
            "artifact_type": "configuration_comparison",
            "control_analysis": [],
            "before": {"payload": {"paths": []}},
            "removed_paths": [], "added_paths": [], "persisting_paths": [],
        },
        sealed_at="2026-12-01T00:00:00Z",
    ).to_json_dict()
    try:
        render_report(document)
    except ValueError as exc:
        assert "control analysis" in str(exc)
    else:
        raise AssertionError("malformed control analysis was rendered")
