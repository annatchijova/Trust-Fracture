"""Level 8 (first cut): GenAI execute_tool spans promote a structural path
to OBSERVED_FLOW the same way `observe` does by hand, and anything that
cannot be correlated is reported, never silently dropped or guessed."""

from __future__ import annotations

from pathlib import Path

from click.testing import CliRunner
import pytest

from trust_fracture.cli import main
from trust_fracture.graph_store import GraphStore
from trust_fracture.otel_ingestion import (
    OtelIngestionError,
    ingest_otlp_trace,
    ingest_otlp_trace_file,
    iter_execute_tool_spans,
    load_otlp_trace_file,
)


def _span(
    *,
    operation: str | None = "execute_tool",
    tool_name: str | None = "demo-tool",
    agent_name: str | None = "demo-agent",
    trace_id: str = "5b8aa5a2d2c872e8321cf37308d69df2",
    span_id: str = "051581bf3cb55c13",
    start_time: str = "1734567890000000000",
) -> dict:
    attributes = []
    if operation is not None:
        attributes.append({"key": "gen_ai.operation.name", "value": {"stringValue": operation}})
    if tool_name is not None:
        attributes.append({"key": "gen_ai.tool.name", "value": {"stringValue": tool_name}})
    if agent_name is not None:
        attributes.append({"key": "gen_ai.agent.name", "value": {"stringValue": agent_name}})
    return {
        "traceId": trace_id,
        "spanId": span_id,
        "name": f"{operation} {tool_name}",
        "startTimeUnixNano": start_time,
        "attributes": attributes,
    }


def _trace(*spans: dict) -> dict:
    return {"resourceSpans": [{"scopeSpans": [{"spans": list(spans)}]}]}


def test_iter_execute_tool_spans_keeps_only_qualifying_spans() -> None:
    trace = _trace(
        _span(),
        _span(operation="chat", tool_name=None, agent_name=None),
        _span(tool_name=None),
        _span(agent_name=None, span_id="no-agent-span"),
    )

    spans = iter_execute_tool_spans(trace)

    assert [span.span_id for span in spans] == ["051581bf3cb55c13", "no-agent-span"]
    assert spans[0].tool_name == "demo-tool"
    assert spans[0].agent_name == "demo-agent"
    assert spans[1].agent_name is None


@pytest.mark.parametrize(
    "trace",
    [
        {"resourceSpans": "oops"},
        {"resourceSpans": ["not-an-object"]},
        {"resourceSpans": [{"scopeSpans": "oops"}]},
        {"resourceSpans": [{"scopeSpans": [{"spans": {"not": "a-list"}}]}]},
        {"resourceSpans": [{"scopeSpans": [{"spans": ["not-an-object"]}]}]},
        {
            "resourceSpans": [
                {
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "traceId": "a" * 32,
                                    "spanId": "b" * 16,
                                    "startTimeUnixNano": "1",
                                    "attributes": [
                                        {"key": ["unhashable"], "value": {"stringValue": "y"}}
                                    ],
                                }
                            ]
                        }
                    ]
                }
            ]
        },
    ],
)
def test_iter_execute_tool_spans_tolerates_malformed_otlp_shapes(trace: dict) -> None:
    """A broken exporter or a crafted file is untrusted input at every
    level of this walk, not only at the attribute-value level -- each of
    these was an uncaught AttributeError/TypeError crash before
    _iter_dicts existed."""
    assert iter_execute_tool_spans(trace) == []


def test_load_otlp_trace_file_rejects_non_otlp_json(tmp_path: Path) -> None:
    path = tmp_path / "not-a-trace.json"
    path.write_text('{"nodes": []}', encoding="utf-8")

    with pytest.raises(OtelIngestionError, match="resourceSpans"):
        load_otlp_trace_file(path)


def test_load_otlp_trace_file_rejects_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "broken.json"
    path.write_text("{not json", encoding="utf-8")

    with pytest.raises(OtelIngestionError, match="not valid JSON"):
        load_otlp_trace_file(path)


@pytest.fixture
def minimal_store(tmp_path: Path) -> GraphStore:
    fixture = Path(__file__).with_name("fixtures") / "minimal_scenario.json"
    database = tmp_path / "otel.rl"
    runner = CliRunner()
    loaded = runner.invoke(main, ["load", str(fixture), "--database", str(database)])
    assert loaded.exit_code == 0, loaded.output
    store = GraphStore(database)
    yield store
    store.close()


def test_ingest_recorded_span_promotes_path_to_observed_flow(minimal_store: GraphStore) -> None:
    from trust_fracture.findings import EpistemicState, classify_path_observation
    from trust_fracture.query import find_bounded_paths

    def current_state() -> EpistemicState:
        result = find_bounded_paths(minimal_store, "agent-1", "tool-1", max_hops=6)
        assert len(result.paths) == 1
        return classify_path_observation(minimal_store, result.paths[0])

    assert current_state() == EpistemicState.POTENTIAL_PATH

    outcomes = ingest_otlp_trace(_trace(_span()), minimal_store)

    assert len(outcomes) == 1
    assert outcomes[0].status == "recorded"
    assert outcomes[0].trace_event_id == "otel:5b8aa5a2d2c872e8321cf37308d69df2:051581bf3cb55c13"
    assert "rel-1" in outcomes[0].reason
    assert current_state() == EpistemicState.OBSERVED_FLOW
    assert minimal_store.common_trace_events("agent-1", "tool-1", relationship_id="rel-1") == (
        outcomes[0].trace_event_id,
    )


def test_ingest_skips_span_naming_an_unknown_tool(minimal_store: GraphStore) -> None:
    outcomes = ingest_otlp_trace(_trace(_span(tool_name="nonexistent-tool")), minimal_store)

    assert outcomes[0].status == "skipped"
    assert "nonexistent-tool" in outcomes[0].reason
    assert minimal_store.common_trace_events("agent-1", "tool-1") == ()


def test_ingest_skips_span_naming_an_unknown_agent(minimal_store: GraphStore) -> None:
    outcomes = ingest_otlp_trace(_trace(_span(agent_name="nonexistent-agent")), minimal_store)

    assert outcomes[0].status == "skipped"
    assert "nonexistent-agent" in outcomes[0].reason


def test_ingest_skips_tool_only_span_with_no_agent(minimal_store: GraphStore) -> None:
    outcomes = ingest_otlp_trace(_trace(_span(agent_name=None)), minimal_store)

    assert outcomes[0].status == "skipped"
    assert "no gen_ai.agent.name" in outcomes[0].reason


def test_ingest_reports_duplicate_on_second_ingest(minimal_store: GraphStore) -> None:
    first = ingest_otlp_trace(_trace(_span()), minimal_store)
    assert first[0].status == "recorded"

    second = ingest_otlp_trace(_trace(_span()), minimal_store)
    assert second[0].status == "duplicate"
    assert "already has observation members" in second[0].reason


@pytest.mark.parametrize("start_time", ["99999999999999999999999", "-99999999999999999999", str(10**300)])
def test_ingest_skips_span_with_timestamp_out_of_range_instead_of_crashing(
    minimal_store: GraphStore, start_time: str,
) -> None:
    outcomes = ingest_otlp_trace(_trace(_span(start_time=start_time)), minimal_store)

    assert outcomes[0].status == "skipped"
    assert "does not convert to a valid timestamp" in outcomes[0].reason
    assert minimal_store.common_trace_events("agent-1", "tool-1") == ()


def test_ingest_otlp_trace_file_reads_from_disk(minimal_store: GraphStore, tmp_path: Path) -> None:
    import json

    trace_path = tmp_path / "trace.json"
    trace_path.write_text(json.dumps(_trace(_span())), encoding="utf-8")

    outcomes = ingest_otlp_trace_file(trace_path, minimal_store)

    assert outcomes[0].status == "recorded"


def test_ingest_otel_cli_command(tmp_path: Path) -> None:
    import json

    runner = CliRunner()
    database = tmp_path / "cli-otel.rl"
    fixture = Path(__file__).with_name("fixtures") / "minimal_scenario.json"
    loaded = runner.invoke(main, ["load", str(fixture), "--database", str(database)])
    assert loaded.exit_code == 0, loaded.output

    trace_path = tmp_path / "trace.json"
    trace_path.write_text(json.dumps(_trace(_span())), encoding="utf-8")

    result = runner.invoke(main, ["ingest-otel", str(trace_path), "--database", str(database)])

    assert result.exit_code == 0, result.output
    assert "[recorded] execute_tool demo-tool" in result.output
    assert "1 of 1 execute_tool span(s) recorded as evidence" in result.output

    with GraphStore(database, read_only=True) as store:
        assert store.common_trace_events("agent-1", "tool-1") != ()


def test_ingest_otel_cli_strips_ansi_escape_sequences_from_an_untrusted_span_name(
    tmp_path: Path,
) -> None:
    """Click's own ANSI stripping (click._compat.strip_ansi) only matches
    CSI sequences and only when stdout is not a tty -- it never strips OSC
    sequences (\\x1b]...) at all. An untrusted span name carrying either
    must not reach terminal-interpretable bytes in this CLI's own output."""
    import json

    runner = CliRunner()
    database = tmp_path / "cli-otel.rl"
    fixture = Path(__file__).with_name("fixtures") / "minimal_scenario.json"
    loaded = runner.invoke(main, ["load", str(fixture), "--database", str(database)])
    assert loaded.exit_code == 0, loaded.output

    evil_name = "\x1b[2J\x1b[H\x1b]0;PWNED\x07execute_tool demo-tool\x1b[31mINJECTED\x1b[0m"
    trace_path = tmp_path / "trace.json"
    trace_path.write_text(json.dumps(_trace(_span(tool_name="demo-tool"))), encoding="utf-8")
    trace = json.loads(trace_path.read_text())
    trace["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["name"] = evil_name
    trace_path.write_text(json.dumps(trace), encoding="utf-8")

    result = runner.invoke(main, ["ingest-otel", str(trace_path), "--database", str(database)])

    assert result.exit_code == 0, result.output
    assert "\x1b" not in result.output
    assert "PWNED" in result.output
    assert "execute_tool demo-tool" in result.output
    assert "INJECTED" in result.output


def test_ingest_otel_cli_strips_newline_from_span_name_to_prevent_log_line_forgery(
    tmp_path: Path,
) -> None:
    """A span name containing a raw newline, with no escape sequence at
    all, used to let one skipped span forge an entire fake standalone
    "[recorded] ..." status line -- confirmed reproducible before this
    fix. The forged content must stay part of the one real status line,
    never become a second line of its own."""
    import json

    runner = CliRunner()
    database = tmp_path / "cli-otel.rl"
    fixture = Path(__file__).with_name("fixtures") / "minimal_scenario.json"
    loaded = runner.invoke(main, ["load", str(fixture), "--database", str(database)])
    assert loaded.exit_code == 0, loaded.output

    forged_line = "[recorded] totally-legit-tool (fake-id): bound to the INVOKES edge FORGED"
    evil_name = f"demo-tool\n{forged_line}"
    trace_path = tmp_path / "trace.json"
    trace_path.write_text(
        json.dumps(_trace(_span(tool_name="nonexistent-tool", agent_name="demo-agent"))),
        encoding="utf-8",
    )
    trace = json.loads(trace_path.read_text())
    trace["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["name"] = evil_name
    trace_path.write_text(json.dumps(trace), encoding="utf-8")

    result = runner.invoke(main, ["ingest-otel", str(trace_path), "--database", str(database)])

    assert result.exit_code == 0, result.output
    lines = [line for line in result.output.splitlines() if line.startswith("[")]
    assert len(lines) == 1, (
        "a span name must never split into more than one status line",
        result.output,
    )
    assert lines[0].startswith("[skipped] demo-tool")
    assert forged_line in lines[0]
