"""Level 8 (first cut): ingest real GenAI tool-execution spans as evidence.

Per OpenTelemetry's GenAI semantic conventions
(https://github.com/open-telemetry/semantic-conventions-genai,
docs/gen-ai/registry/spans/gen_ai.execute_tool.md -- status: Development as
of this writing), a span with gen_ai.operation.name = "execute_tool"
records a real tool invocation, naming the tool (gen_ai.tool.name,
Required) and, when available, the agent that invoked it
(gen_ai.agent.name, Conditionally Required).

This module turns such spans, read from a standard OTLP/JSON trace export,
into the same TraceEvent evidence `trust-fracture observe` records by hand
-- never a parallel evidence model (both call GraphStore.record_observation).
A span is only recorded when its own names resolve, with no ambiguity, to
existing graph node names; this module never invents, renames, or grows a
graph node from trace data, only the other direction. Everything it cannot
confidently correlate is reported, not silently dropped --
docs/EPISTEMIC_MODEL.md's standard applies to how evidence enters the
graph, not only to how a finding reads it back out.

What this does not do (by design, not yet reached): ingest spans from any
GenAI operation other than execute_tool, correlate by anything other than
an exact, case-sensitive name match, or read from the OTLP protobuf/gRPC
wire format -- only the JSON export.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from trust_fracture.graph_store import GraphStore, GraphStoreError
from trust_fracture.schema import NodeType, RelationshipType

EXECUTE_TOOL_OPERATION = "execute_tool"


class OtelIngestionError(ValueError):
    """Raised when a file is not a readable OTLP/JSON trace export."""


@dataclass(frozen=True)
class OtelToolSpan:
    """One execute_tool span, attributes already decoded to Python values."""

    trace_id: str
    span_id: str
    name: str
    start_time_unix_nano: int
    tool_name: str
    agent_name: str | None


@dataclass(frozen=True)
class IngestOutcome:
    trace_event_id: str
    span_name: str
    status: Literal["recorded", "skipped", "duplicate"]
    reason: str


def load_otlp_trace_file(path: str | Path) -> dict[str, Any]:
    trace_path = Path(path)
    try:
        raw_text = trace_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise OtelIngestionError(f"cannot read OTLP trace file {trace_path}: {exc}") from exc
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise OtelIngestionError(f"{trace_path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict) or "resourceSpans" not in data:
        raise OtelIngestionError(
            f"{trace_path} does not look like an OTLP/JSON trace export "
            "(expected a top-level 'resourceSpans' array)"
        )
    return data


def _decode_string_attribute(value: Any) -> str | None:
    """Only the `stringValue` AnyValue variant is read: every attribute
    this module matches on (gen_ai.operation.name, gen_ai.tool.name,
    gen_ai.agent.name) is defined as `string` by the semantic conventions.
    A differently typed value for one of these keys is treated as absent,
    not coerced."""
    if isinstance(value, dict):
        string_value = value.get("stringValue")
        if isinstance(string_value, str):
            return string_value
    return None


def _iter_dicts(value: Any, key: str) -> list[dict[str, Any]]:
    """`value.get(key)`, filtered to the dict entries of whatever that
    actually is. An OTLP/JSON trace export is untrusted, possibly
    malformed input (a broken exporter, not only an adversary): any of
    resourceSpans/scopeSpans/spans/attributes can legally be missing, and
    an attacker or a bug can make any of them the wrong JSON type (a
    string where a list was expected, a list of strings where a list of
    objects was expected) -- confirmed reachable as an uncaught
    AttributeError/TypeError crash during this module's own build.
    Anything not shaped like a list of objects contributes nothing here,
    silently; this function's contract is "best-effort structural
    parsing", not validation -- ingest_otlp_trace reports what it did and
    did not act on at the span level, not at this level."""
    if not isinstance(value, dict):
        return []
    items = value.get(key)
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def iter_execute_tool_spans(trace: dict[str, Any]) -> list[OtelToolSpan]:
    """Every `gen_ai.execute_tool` span in an OTLP/JSON trace export that
    carries a required gen_ai.tool.name. A span missing it is not a GenAI
    tool-execution span under the semantic convention's own rule and is
    skipped here -- silently from this function's point of view; the
    caller (ingest_otlp_trace) is responsible for reporting what it does
    and does not act on."""
    spans: list[OtelToolSpan] = []
    for resource_span in _iter_dicts(trace, "resourceSpans"):
        for scope_span in _iter_dicts(resource_span, "scopeSpans"):
            for span in _iter_dicts(scope_span, "spans"):
                attributes = {
                    entry["key"]: entry.get("value")
                    for entry in _iter_dicts(span, "attributes")
                    if isinstance(entry.get("key"), str)
                }
                operation_name = _decode_string_attribute(attributes.get("gen_ai.operation.name"))
                if operation_name != EXECUTE_TOOL_OPERATION:
                    continue
                tool_name = _decode_string_attribute(attributes.get("gen_ai.tool.name"))
                if tool_name is None:
                    continue
                agent_name = _decode_string_attribute(attributes.get("gen_ai.agent.name"))
                try:
                    start_time_unix_nano = int(span["startTimeUnixNano"])
                except (KeyError, TypeError, ValueError):
                    continue
                trace_id = span.get("traceId")
                span_id = span.get("spanId")
                if not isinstance(trace_id, str) or not isinstance(span_id, str):
                    continue
                spans.append(
                    OtelToolSpan(
                        trace_id=trace_id,
                        span_id=span_id,
                        name=span.get("name") or f"{EXECUTE_TOOL_OPERATION} {tool_name}",
                        start_time_unix_nano=start_time_unix_nano,
                        tool_name=tool_name,
                        agent_name=agent_name,
                    )
                )
    return spans


def ingest_otlp_trace(
    trace: dict[str, Any], store: GraphStore, *, provenance: str = "otel-ingest"
) -> list[IngestOutcome]:
    """Correlate execute_tool spans to existing graph nodes by exact,
    case-sensitive name match and record each one as a real TraceEvent.
    Never creates a node: a span naming a tool or agent this graph does
    not already have is reported as skipped, not silently absorbed and
    not used to grow the graph on unverified say-so from a trace."""
    outcomes: list[IngestOutcome] = []
    for span in iter_execute_tool_spans(trace):
        trace_event_id = f"otel:{span.trace_id}:{span.span_id}"

        if span.agent_name is None:
            outcomes.append(
                IngestOutcome(
                    trace_event_id,
                    span.name,
                    "skipped",
                    "span has gen_ai.tool.name but no gen_ai.agent.name -- an "
                    "observation needs at least two distinct correlated nodes, "
                    "a tool alone is not enough",
                )
            )
            continue

        try:
            tool_id = store.find_node_id_by_property(NodeType.TOOL, "name", span.tool_name)
        except GraphStoreError as exc:
            outcomes.append(IngestOutcome(trace_event_id, span.name, "skipped", str(exc)))
            continue
        if tool_id is None:
            outcomes.append(
                IngestOutcome(
                    trace_event_id,
                    span.name,
                    "skipped",
                    f"no Tool node named {span.tool_name!r} in this graph",
                )
            )
            continue

        try:
            agent_id = store.find_node_id_by_property(NodeType.AGENT, "name", span.agent_name)
        except GraphStoreError as exc:
            outcomes.append(IngestOutcome(trace_event_id, span.name, "skipped", str(exc)))
            continue
        if agent_id is None:
            outcomes.append(
                IngestOutcome(
                    trace_event_id,
                    span.name,
                    "skipped",
                    f"no Agent node named {span.agent_name!r} in this graph",
                )
            )
            continue

        relationship_id = store.find_relationship_id_between(
            agent_id, tool_id, RelationshipType.INVOKES
        )
        try:
            observed_at = datetime.fromtimestamp(
                span.start_time_unix_nano / 1_000_000_000, tz=timezone.utc
            ).isoformat()
        except (ValueError, OverflowError, OSError) as exc:
            # A span's own startTimeUnixNano is attacker- or
            # instrumentation-bug-controlled content, same as any other
            # attribute on it (confirmed reachable: an out-of-range or
            # absurdly large value otherwise raises uncaught here and
            # aborts every remaining span in the file, not just this one).
            outcomes.append(
                IngestOutcome(
                    trace_event_id,
                    span.name,
                    "skipped",
                    f"startTimeUnixNano {span.start_time_unix_nano} does not "
                    f"convert to a valid timestamp: {exc}",
                )
            )
            continue

        try:
            store.record_observation(
                trace_event_id,
                observed_at,
                (agent_id, tool_id),
                relationship_id=relationship_id,
                provenance=provenance,
            )
        except GraphStoreError as exc:
            status: Literal["skipped", "duplicate"] = (
                "duplicate" if "already has observation members" in str(exc) else "skipped"
            )
            outcomes.append(IngestOutcome(trace_event_id, span.name, status, str(exc)))
            continue

        outcomes.append(
            IngestOutcome(
                trace_event_id,
                span.name,
                "recorded",
                (
                    f"bound to the INVOKES edge {relationship_id!r}"
                    if relationship_id is not None
                    else "recorded without binding a specific structural edge "
                    "(no single INVOKES relationship found between these two nodes)"
                ),
            )
        )
    return outcomes


def ingest_otlp_trace_file(
    path: str | Path, store: GraphStore, *, provenance: str = "otel-ingest"
) -> list[IngestOutcome]:
    return ingest_otlp_trace(load_otlp_trace_file(path), store, provenance=provenance)
