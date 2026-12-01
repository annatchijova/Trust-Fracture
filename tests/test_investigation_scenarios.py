"""Exercise the Level 4 synthetic investigation scenario pairs end to end."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from click.testing import CliRunner
import pytest

from trust_fracture.cli import main
from trust_fracture.graph_store import GraphStore

FIXTURE = Path(__file__).with_name("fixtures") / "investigation_scenarios.json"
VERIFIER = Path(__file__).resolve().parents[1] / "scripts" / "verify_finding.py"

SCENARIOS = ("tool-output", "retrieved-document", "confused-deputy")


@pytest.mark.parametrize(
    "scenario_key", SCENARIOS, ids=SCENARIOS
)
@pytest.mark.parametrize("variant", ("vulnerable", "protected"))
def test_scenario_variant_loads_investigates_and_seals(
    scenario_key: str,
    variant: str,
    tmp_path: Path,
) -> None:
    prefix = f"{scenario_key}-{variant}"
    source_id = f"{prefix}-source"
    actor_id = f"{prefix}-actor"
    operation_id = f"{prefix}-operation"
    target_id = f"{prefix}-target"
    expected_state = "POTENTIAL_PATH" if variant == "vulnerable" else "INSUFFICIENT_EVIDENCE"
    expected_path = (
        [
            source_id,
            f"{prefix}-artifact",
            actor_id,
            f"{prefix}-tool",
            operation_id,
            target_id,
        ]
        if variant == "vulnerable"
        else []
    )

    runner = CliRunner()
    database = tmp_path / f"{prefix}.rl"
    common_database_args = ["--database", str(database)]
    loaded = runner.invoke(main, ["load", str(FIXTURE), *common_database_args])
    assert loaded.exit_code == 0, (loaded.output, loaded.exception)
    with GraphStore(database, read_only=True) as store:
        assert store.get_node(source_id) is not None, source_id
        assert store.get_node(target_id) is not None, target_id

    tool_id = f"{prefix}-tool"
    authority = runner.invoke(
        main,
        ["authority", *common_database_args, "--actor", tool_id, "--operation", operation_id],
    )
    assert authority.exit_code == 0, (authority.output, authority.exception)
    assert f"{tool_id} holds every permission {operation_id} requires" in authority.output
    assert "not evaluated here" in authority.output

    investigation = runner.invoke(
        main,
        [
            "investigate",
            *common_database_args,
            "--source",
            source_id,
            "--target",
            target_id,
            "--max-hops",
            "5",
        ],
    )
    assert investigation.exit_code == 0, (investigation.output, investigation.exception)
    if variant == "vulnerable":
        assert "paths found: 1 (max_hops=5)" in investigation.output
        assert all(node_id in investigation.output for node_id in expected_path)
        assert "content-vs-execution-context" in investigation.output
        assert "agent-vs-tool" in investigation.output
        assert "tool-vs-protected-resource" in investigation.output
    else:
        assert "paths found: 0 (max_hops=5)" in investigation.output
        assert "path 0:" not in investigation.output

    finding_path = tmp_path / f"{prefix}-finding.json"
    sealed = runner.invoke(
        main,
        [
            "seal-finding",
            *common_database_args,
            "--source",
            source_id,
            "--target",
            target_id,
            "--actor",
            tool_id,
            "--operation",
            operation_id,
            "--finding-id",
            prefix,
            "--max-hops",
            "5",
            "--out",
            str(finding_path),
        ],
    )
    assert sealed.exit_code == 0, (sealed.output, sealed.exception)
    document = json.loads(finding_path.read_text(encoding="utf-8"))
    payload = document["payload"]
    assert payload["epistemic_state"] == expected_state
    assert payload["actor_id"] == tool_id
    assert payload["path_node_ids"] == expected_path
    assert payload["trace_event_ids"] == []
    if variant == "vulnerable":
        assert any("no TraceEvent backs" in reason for reason in payload["reasons"])
    else:
        assert payload["reasons"] == ["no path found within max_hops=5"]

    verification = subprocess.run(
        [sys.executable, "-I", "-S", str(VERIFIER), str(finding_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verification.returncode == 0, verification.stderr


def test_scenario_catalog_contains_no_fabricated_trace_evidence() -> None:
    catalog = json.loads(FIXTURE.read_text(encoding="utf-8"))
    relationship_types = {relationship["type"] for relationship in catalog["relationships"]}
    assert "OBSERVED_IN" not in relationship_types
    assert "TraceEvent" not in {node["type"] for node in catalog["nodes"]}
    assert sum(node["type"] == "Control" for node in catalog["nodes"]) == 3
