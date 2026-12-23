"""Level 1 persistence layer: the only module that talks to Relate directly.

Per docs/ARCHITECTURE.md layer 3 ("Graph persistence"): no other layer in
this project opens a Relate connection directly, and this module does not
interpret scenario input itself (that is layers 1-2, ingestion/
normalization) or evaluate rules (layer 5).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any

import relate

from trust_fracture.schema import (
    SCHEMA_VERSION,
    EpistemicStatus,
    NodeType,
    OBSERVATION_ONLY_TYPES,
    PROPAGATION_RELATIONSHIP_TYPES,
    RelationshipType,
)

Scalar = str | int | float | bool | None
Properties = Mapping[str, Scalar]

# Property keys are spliced into Cypher statement text (see create_node) --
# Relate's parameter binding covers values, never map keys. A key outside
# this shape is rejected before it reaches the query string, closing the
# Cypher-injection path confirmed in the Level 1 red-team review (a crafted
# key such as "a:1}) MATCH (v) DETACH DELETE v //" otherwise breaks out of
# the property map).
_SAFE_PROPERTY_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Reserved node metadata fields the trusted layers attach at creation time
# (docs/GRAPH_MODEL.md "Metadata on every relevant relationship" /
# docs/ARCHITECTURE.md layer 2). A scenario-supplied property under one of
# these names must never be allowed to silently win a dict-merge against
# the caller-supplied, trusted value -- confirmed reachable in the Level 1
# red-team review.
_RESERVED_NODE_FIELDS = frozenset({"id", "provenance", "schema_version"})


class GraphStoreError(ValueError):
    """Raised when a caller tries to persist a node or relationship that
    violates the epistemic classification rules in docs/GRAPH_MODEL.md, or
    supplies a property key that is unsafe or reserved, before any write
    reaches Relate."""


class GraphStore:
    """Thin, schema-aware wrapper around a single Relate connection.

    One GraphStore wraps one Relate database (one writer process, per the
    relate-db SDK's own constraint) and is responsible for attaching the
    mandatory metadata (epistemic_status, provenance, schema_version) at
    node/relationship creation time, never after the fact.
    """

    def __init__(self, path: str | Path, *, read_only: bool = False) -> None:
        try:
            self._db = relate.connect(str(path), read_only=read_only)
        except relate.Error as exc:
            raise GraphStoreError(str(exc)) from exc

    def __enter__(self) -> "GraphStore":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._db.close()

    def _execute(self, query: str, params: dict[str, Scalar] | None = None) -> Any:
        """The one place this project's own exception type learns about a
        native Relate failure (e.g. a locked-storage error from a
        concurrent writer, docs/SECURITY_REVIEW_LEVEL4.md) -- every other
        layer only ever needs to catch GraphStoreError."""
        try:
            if params is None:
                return self._db.execute(query)
            return self._db.execute(query, params)
        except relate.Error as exc:
            raise GraphStoreError(str(exc)) from exc

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Commit related statements together on this store's connection."""
        if not self._db.autocommit:
            raise GraphStoreError("nested graph transactions are unsupported")
        self._db.autocommit = False
        try:
            yield
            self._db.commit()
        except relate.Error as exc:
            self._db.rollback()
            self._db.autocommit = True
            raise GraphStoreError(str(exc)) from exc
        except BaseException:
            self._db.rollback()
            # Enabling autocommit can commit an open transaction.
            self._db.autocommit = True
            raise
        else:
            self._db.autocommit = True

    def require_scenario_ids_available(
        self, node_ids: Iterable[str], relationship_ids: Iterable[str]
    ) -> None:
        """Reject scenario identifiers already present in this database."""
        for node_id in node_ids:
            self._require_node_id_absent(node_id)

        for relationship_id in relationship_ids:
            self._require_relationship_id_absent(relationship_id)

    def _require_node_id_absent(self, node_id: str) -> None:
        count = self._execute(
            "MATCH (n {id: $id}) RETURN count(n) AS n", {"id": node_id}
        ).single()["n"]
        if count:
            raise GraphStoreError(
                f"node id {node_id!r} already exists; node IDs must be globally unique"
            )

    def _require_relationship_id_absent(self, relationship_id: str) -> None:
        count = self._execute(
            "MATCH ()-[r]->() WHERE r.id = $id RETURN count(r) AS n",
            {"id": relationship_id},
        ).single()["n"]
        if count:
            raise GraphStoreError(
                f"relationship id {relationship_id!r} already exists; "
                "relationship IDs must be globally unique"
            )

    def create_node(
        self,
        node_type: NodeType,
        node_id: str,
        properties: Properties = {},
        *,
        provenance: str,
    ) -> None:
        self._require_node_id_absent(node_id)
        for key in properties:
            if key in _RESERVED_NODE_FIELDS:
                raise GraphStoreError(
                    f"property key {key!r} is reserved for trusted metadata "
                    "attached at creation time and cannot be supplied as a "
                    "scenario property (docs/GRAPH_MODEL.md)"
                )
            if not _SAFE_PROPERTY_KEY.match(key):
                raise GraphStoreError(
                    f"property key {key!r} is not a safe identifier "
                    f"(must match {_SAFE_PROPERTY_KEY.pattern})"
                )

        params: dict[str, Scalar] = {
            "id": node_id,
            "provenance": provenance,
            "schema_version": SCHEMA_VERSION,
            **properties,
        }
        assignments = ", ".join(f"{key}: ${key}" for key in params)
        self._execute(
            f"CREATE (n:{node_type.value} {{{assignments}}})",
            params,
        )

    def _require_exactly_one_node(self, node_id: str) -> None:
        count = self._execute(
            "MATCH (n {id: $id}) RETURN count(n) AS n", {"id": node_id}
        ).single()["n"]
        if count == 0:
            raise GraphStoreError(f"no node with id {node_id!r} exists")
        if count > 1:
            raise GraphStoreError(
                f"id {node_id!r} matches {count} nodes -- ids must be "
                "globally unique (docs/GRAPH_MODEL.md); refusing to create "
                "a relationship that would silently fan out across all of them"
            )

    def create_relationship(
        self,
        rel_type: RelationshipType,
        source_id: str,
        target_id: str,
        *,
        relationship_id: str,
        epistemic_status: EpistemicStatus,
        provenance: str,
        run_id: str | None = None,
        observed_at: str | None = None,
        observed_relationship_id: str | None = None,
    ) -> None:
        self._require_relationship_id_absent(relationship_id)
        if observed_relationship_id is not None:
            if rel_type is not RelationshipType.OBSERVED_IN:
                raise GraphStoreError("only OBSERVED_IN may record an observed relationship ID")
            endpoints = self._observable_relationship_endpoints(observed_relationship_id)
            if endpoints is None or source_id not in endpoints:
                raise GraphStoreError(
                    f"observed relationship {observed_relationship_id!r} must be a unique "
                    f"structural relationship incident to node {source_id!r}"
                )
        if rel_type in OBSERVATION_ONLY_TYPES:
            if epistemic_status is not EpistemicStatus.FACT or observed_at is None:
                raise GraphStoreError(
                    f"{rel_type.value} exists only when a real trace backs it "
                    "(docs/GRAPH_MODEL.md): requires epistemic_status=FACT "
                    "and a concrete observed_at timestamp, got "
                    f"epistemic_status={epistemic_status.value!r}, "
                    f"observed_at={observed_at!r}"
                )
            timestamp_error = (
                "observed_at must be an ISO 8601 timestamp with an explicit UTC offset, "
                f"got {observed_at!r}"
            )
            try:
                timestamp = datetime.fromisoformat(observed_at)
            except ValueError as exc:
                raise GraphStoreError(timestamp_error) from exc
            if timestamp.utcoffset() is None:
                raise GraphStoreError(timestamp_error)

        # Confirmed by the Level 2 red-team review: without this check,
        # MATCH (a {id: $sid}), (b {id: $tid}) resolves ambiguously when
        # ids collide across node types (the low-level Relate store does not
        # enforce global id uniqueness), and the subsequent
        # CREATE then runs once per matched (a, b) pair -- silently
        # writing one relationship per collision instead of the single
        # edge the caller asked for.
        self._require_exactly_one_node(source_id)
        self._require_exactly_one_node(target_id)

        if rel_type in OBSERVATION_ONLY_TYPES:
            trace_count = self._execute(
                "MATCH (event:TraceEvent {id: $id}) RETURN count(event) AS n",
                {"id": target_id},
            ).single()["n"]
            if trace_count != 1:
                raise GraphStoreError(f"{rel_type.value} target {target_id!r} must be a TraceEvent")

        params: dict[str, Scalar] = {
            "sid": source_id,
            "tid": target_id,
            "id": relationship_id,
            "epistemic_status": epistemic_status.value,
            "provenance": provenance,
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "observed_at": observed_at,
            "observed_relationship_id": observed_relationship_id,
        }
        self._execute(
            """
            MATCH (a {id: $sid}), (b {id: $tid})
            CREATE (a)-[r:%s {
                id: $id,
                epistemic_status: $epistemic_status,
                provenance: $provenance,
                schema_version: $schema_version,
                run_id: $run_id,
                observed_at: $observed_at,
                observed_relationship_id: $observed_relationship_id
            }]->(b)
            """
            % rel_type.value,
            params,
        )

    def count_nodes(self, node_type: NodeType) -> int:
        row = self._execute(
            f"MATCH (n:{node_type.value}) RETURN count(n) AS n"
        ).single()
        count = row["n"]
        assert isinstance(count, int)
        return count

    # Hard ceiling on bounded-reachability hop counts, independent of
    # whatever max_hops a Level 2 caller requests. Relate itself allows up
    # to 2000 (--max-traversal-depth); this project's own cap is far
    # tighter because the explicit design decision deferred in
    # docs/GRAPH_MODEL.md is now made here: the scenario corpus (Level 4)
    # is tens of nodes, not a production-scale graph, and an investigator
    # asking "is X reachable from Y" has no use for a path the Cypher
    # planner had to search 500 hops to find in a graph this small --
    # that signals a malformed query, not a deep investigation.
    MAX_ALLOWED_HOPS = 20

    def paths_between(
        self,
        source_id: str,
        target_id: str,
        *,
        max_hops: int,
        relationship_types: frozenset[RelationshipType],
        max_paths: int | None = None,
    ) -> list[dict[str, Any]]:
        """Bounded-reachability raw path fetch, restricted to
        `relationship_types` and traversed without regard to each edge's
        stored direction (see schema.PROPAGATION_RELATIONSHIP_TYPES for
        why: stored direction encodes who acted, not which way influence
        could propagate). Returns each path in relate's lossless
        `Path.to_dict()` shape -- callers (query.py) turn this into a
        typed, epistemically-labeled result; this method does not
        interpret or label anything, per docs/ARCHITECTURE.md's layer
        split between persistence (3) and query (4).
        """
        if not isinstance(max_hops, int) or not (1 <= max_hops <= self.MAX_ALLOWED_HOPS):
            raise GraphStoreError(
                f"max_hops must be an integer between 1 and {self.MAX_ALLOWED_HOPS}, "
                f"got {max_hops!r}"
            )
        if not relationship_types:
            raise GraphStoreError("relationship_types must be non-empty")
        if max_paths is not None and (type(max_paths) is not int or not 1 <= max_paths <= 1000):
            raise GraphStoreError("max_paths must be an integer between 1 and 1000")
        # relationship_types comes from a closed enum (schema.RelationshipType)
        # and max_hops is validated as a bounded int above -- both safe to
        # interpolate. Cypher's variable-length pattern bound is not
        # parameterizable (confirmed empirically: relate, like standard
        # Cypher, requires a literal integer range here).
        type_pattern = "|".join(sorted(rel_type.value for rel_type in relationship_types))
        row_limit = "" if max_paths is None else f" LIMIT {max_paths + 1}"
        cursor = self._execute(
            "MATCH p = (src {id: $source_id})-[:%s*1..%d]-(dst {id: $target_id}) RETURN p"
            % (type_pattern, max_hops) + row_limit,
            {"source_id": source_id, "target_id": target_id},
        )
        paths = [row["p"].to_dict() for row in cursor]
        if max_paths is not None and len(paths) > max_paths:
            raise GraphStoreError(f"path budget exceeded ({max_paths}); narrow the investigation")
        return paths

    def outgoing_related_ids(
        self, node_id: str, rel_type: RelationshipType
    ) -> tuple[str, ...]:
        """The `id` of every node reachable from `node_id` by one outgoing
        `rel_type` edge. Used by authority.py for REQUIRES_PERMISSION,
        HAS_PERMISSION, and GOVERNED_BY -- a single generic query rather
        than three near-identical ones, since all three are "one hop,
        fixed relationship type, return the neighbor's id"."""
        cursor = self._execute(
            f"MATCH (a {{id: $id}})-[:{rel_type.value}]->(b) RETURN b.id AS id",
            {"id": node_id},
        )
        return tuple(row["id"] for row in cursor)

    def has_trace_members(self, trace_event_id: str) -> bool:
        row = self._execute(
            "MATCH ()-[:OBSERVED_IN]->(t:TraceEvent {id: $id}) RETURN count(t) AS n",
            {"id": trace_event_id},
        ).single()
        return bool(row["n"])

    def _observable_relationship_endpoints(self, relationship_id: str) -> frozenset[str] | None:
        rows = self._execute(
            "MATCH (a)-[r]->(b) WHERE r.id = $id "
            "RETURN a.id AS source, b.id AS target, type(r) AS kind",
            {"id": relationship_id},
        ).fetch(2)
        if len(rows) != 1 or rows[0]["kind"] not in PROPAGATION_RELATIONSHIP_TYPES:
            return None
        return frozenset((rows[0]["source"], rows[0]["target"]))

    def common_trace_events(
        self, node_a_id: str, node_b_id: str, *, relationship_id: str | None = None,
    ) -> tuple[str, ...]:
        """Return shared traces, optionally requiring explicit evidence of an edge."""
        if relationship_id is not None and self._observable_relationship_endpoints(
            relationship_id
        ) != frozenset((node_a_id, node_b_id)):
            return ()
        cursor = self._execute(
            "MATCH (a {id: $a})-[left:OBSERVED_IN]->(t:TraceEvent)"
            "<-[right:OBSERVED_IN]-(b {id: $b}) "
            "WHERE $edge_id IS NULL OR "
            "(left.observed_relationship_id = $edge_id AND "
            "right.observed_relationship_id = $edge_id AND "
            "left.observed_at = right.observed_at) "
            "WITH DISTINCT t MATCH ()-[membership:OBSERVED_IN]->(t) "
            "WITH t, count(membership) AS total, count(DISTINCT membership.id) AS distinct_ids "
            "WHERE total = distinct_ids RETURN DISTINCT t.id AS id",
            {"a": node_a_id, "b": node_b_id, "edge_id": relationship_id},
        )
        return tuple(row["id"] for row in cursor)

    def get_node_record(self, node_id: str) -> dict[str, Any]:
        """Return one typed node; missing or ambiguous IDs fail closed (ADR-002)."""
        rows = self._execute(
            "MATCH (n {id: $id}) RETURN n", {"id": node_id}
        ).fetch(2)
        if len(rows) != 1:
            raise GraphStoreError(f"node {node_id!r} must exist exactly once")
        return dict(rows[0]["n"].to_dict())

    def get_relationship_record(self, relationship_id: str) -> dict[str, Any]:
        """Return one edge with stored endpoints and metadata, without SDK IDs."""
        rows = self._execute(
            "MATCH (a)-[r]->(b) WHERE r.id = $id "
            "RETURN a.id AS source, b.id AS target, type(r) AS kind, r",
            {"id": relationship_id},
        ).fetch(2)
        if len(rows) != 1:
            raise GraphStoreError(f"propagation relationship {relationship_id!r} must exist exactly once")
        row = rows[0]
        return {
            "source_id": row["source"], "target_id": row["target"],
            "type": row["kind"], "properties": dict(row["r"].properties),
        }

    def get_node(self, node_id: str) -> dict[str, Scalar] | None:
        # relate's Cursor.single() raises ResultNotSingleError on zero rows
        # (verified empirically against relate-db 1.2.0, not assumed from
        # the skill doc's prose alone) -- fetch(2) and check the count
        # ourselves instead of relying on single()'s exception as control
        # flow for the ordinary "not found" case.
        rows = self._execute(
            "MATCH (n {id: $id}) RETURN n AS n", {"id": node_id}
        ).fetch(2)
        if not rows:
            return None
        node = rows[0]["n"]
        return dict(node.properties)

    def find_node_id_by_property(
        self, node_type: NodeType, property_name: str, value: Scalar
    ) -> str | None:
        """Look up a node of a given type by one of its own properties, not
        its id. Used by external-evidence ingestion (otel_ingestion.py) to
        correlate a real trace's own names back to graph node ids -- node
        ids are never guessed the other way around, from a trace into the
        graph.

        Fails closed on ambiguity: more than one node of this type sharing
        the same property value is refused rather than picking one, since a
        silent pick could bind a real trace event to the wrong node.
        """
        if not _SAFE_PROPERTY_KEY.match(property_name):
            raise GraphStoreError(
                f"property name {property_name!r} is not a safe identifier "
                f"(must match {_SAFE_PROPERTY_KEY.pattern})"
            )
        rows = self._execute(
            f"MATCH (n:{node_type.value} {{{property_name}: $value}}) RETURN n.id AS id",
            {"value": value},
        ).fetch(2)
        if not rows:
            return None
        if len(rows) > 1:
            raise GraphStoreError(
                f"{property_name}={value!r} matches more than one {node_type.value} "
                "node; refusing to pick one arbitrarily"
            )
        node_id = rows[0]["id"]
        assert isinstance(node_id, str)
        return node_id

    def find_relationship_id_between(
        self, source_id: str, target_id: str, rel_type: RelationshipType
    ) -> str | None:
        """The id of the single structural `rel_type` edge from source_id to
        target_id, if exactly one exists. More than one is reported as
        ambiguous (None) rather than picked arbitrarily -- same fail-closed
        rule as find_node_id_by_property."""
        rows = self._execute(
            f"MATCH (a {{id: $sid}})-[r:{rel_type.value}]->(b {{id: $tid}}) RETURN r.id AS id",
            {"sid": source_id, "tid": target_id},
        ).fetch(2)
        if len(rows) != 1:
            return None
        relationship_id = rows[0]["id"]
        assert isinstance(relationship_id, str)
        return relationship_id

    def record_observation(
        self,
        trace_event_id: str,
        observed_at: str,
        node_ids: tuple[str, ...],
        *,
        relationship_id: str | None,
        provenance: str,
    ) -> None:
        """Record a real TraceEvent and link the given nodes to it
        (docs/EPISTEMIC_MODEL.md, B -> C evidence). Shared by the `observe`
        CLI command and any other trusted evidence source
        (otel_ingestion.py), so there is exactly one place this transaction
        is written rather than one copy per ingestion path."""
        if len(node_ids) < 2 or len(set(node_ids)) != len(node_ids):
            raise GraphStoreError("observation requires at least two distinct node ids without repeats")
        if relationship_id is not None and len(node_ids) != 2:
            raise GraphStoreError("a specific observed relationship requires exactly two endpoint nodes")

        with self.transaction():
            if self.get_node(trace_event_id) is None:
                self.create_node(NodeType.TRACE_EVENT, trace_event_id, provenance=provenance)
            elif self.has_trace_members(trace_event_id):
                raise GraphStoreError(f"TraceEvent {trace_event_id!r} already has observation members")
            for index, node_id in enumerate(node_ids):
                self.create_relationship(
                    RelationshipType.OBSERVED_IN,
                    node_id,
                    trace_event_id,
                    relationship_id=f"{trace_event_id}-observed-{index}",
                    epistemic_status=EpistemicStatus.FACT,
                    provenance=provenance,
                    observed_at=observed_at,
                    observed_relationship_id=relationship_id,
                )
