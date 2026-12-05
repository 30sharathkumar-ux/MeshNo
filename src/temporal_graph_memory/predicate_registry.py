"""Load, persist, and resolve the predicate definitions that govern slots."""

from __future__ import annotations

import argparse
import json
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, JsonValue, field_validator

from temporal_graph_memory.config import Settings
from temporal_graph_memory.graph_store import FalkorDBGraphStore, GraphStore
from temporal_graph_memory.schema import ClaimRecord, apply_migrations, validate_slot_window
from temporal_graph_memory.slots import SlotKey, canonical_text

UnknownPolicy = Literal["reject", "auto-register", "ask"]

_WRITE_DEFINITIONS = """
UNWIND $definitions AS definition
MERGE (p:Predicate {{name: definition.name}})
{assignment} p.cardinality = definition.cardinality,
    p.value_type = definition.value_type,
    p.normalizer = definition.normalizer,
    p.scope_dimensions = definition.scope_dimensions,
    p.refinement_comparator = definition.refinement_comparator,
    p.default_policy_hints = definition.default_policy_hints
"""

_LOOKUP = """
MATCH (p:Predicate {name: $name})
RETURN p.name, p.cardinality, p.value_type, p.normalizer, p.scope_dimensions,
       p.refinement_comparator, p.default_policy_hints, properties(p)
"""

_REGISTER_UNKNOWN = """
MERGE (p:Predicate {name: $name})
ON CREATE SET p.cardinality = $cardinality,
              p.value_type = $value_type,
              p.normalizer = $normalizer,
              p.scope_dimensions = $scope_dimensions,
              p.refinement_comparator = $refinement_comparator,
              p.default_policy_hints = $default_policy_hints
RETURN p.name, p.cardinality, p.value_type, p.normalizer, p.scope_dimensions,
       p.refinement_comparator, p.default_policy_hints
"""


class PredicateDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    name: str
    cardinality: Literal["single", "multi"]
    value_type: Literal["string", "boolean", "integer", "number", "numeric-range"]
    normalizer: Literal["identity", "trim", "casefold"]
    scope_dimensions: tuple[str, ...]
    refinement_comparator: Literal["none", "version-prefix", "numeric-range-narrowing"]
    default_policy_hints: dict[str, JsonValue]

    @field_validator("name")
    @classmethod
    def normalize_name(cls, name: str) -> str:
        return canonical_text(name)

    @field_validator("scope_dimensions")
    @classmethod
    def normalize_dimensions(cls, names: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(sorted(canonical_text(name) for name in names))
        if len(set(normalized)) != len(normalized):
            raise ValueError("Duplicate scope dimensions")
        return normalized

    def normalize_value(self, value: str) -> str:
        """Apply the declared normalizer to the claim's stored text value."""
        if self.normalizer == "trim":
            return value.strip()
        if self.normalizer == "casefold":
            return canonical_text(value)
        return value

    def graph_properties(self) -> dict[str, object]:
        properties: dict[str, object] = self.model_dump(mode="json")
        properties["default_policy_hints"] = json.dumps(
            self.default_policy_hints, allow_nan=False, sort_keys=True, separators=(",", ":")
        )
        return properties

    @classmethod
    def from_graph(cls, row: tuple[object, ...]) -> PredicateDefinition:
        name, cardinality, value_type, normalizer, dimensions, comparator, hints = row
        return cls.model_validate(
            {
                "name": name,
                "cardinality": cardinality,
                "value_type": "string" if value_type is None else value_type,
                "normalizer": "identity" if normalizer is None else normalizer,
                "scope_dimensions": () if dimensions is None else dimensions,
                "refinement_comparator": "none" if comparator is None else comparator,
                "default_policy_hints": {} if hints is None else json.loads(str(hints)),
            }
        )


class RegistrySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unknown_policy: UnknownPolicy = "auto-register"
    predicates: list[PredicateDefinition]


class UnknownPredicateError(ValueError):
    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(f"Unknown predicate: {name}")


class PredicateChoiceRequired(UnknownPredicateError):
    """The caller must obtain a definition before proceeding."""

    @property
    def question(self) -> str:
        return f"How should the predicate {self.name!r} be defined?"


class PredicateRegistry:
    def __init__(self, store: GraphStore, unknown_policy: UnknownPolicy = "auto-register") -> None:
        if unknown_policy not in ("auto-register", "reject", "ask"):
            raise ValueError(f"Unsupported unknown predicate policy: {unknown_policy}")
        self._store = store
        self._unknown_policy = unknown_policy
        self._logger = logging.getLogger(__name__)

    @classmethod
    def from_yaml(
        cls, store: GraphStore, path: Path, *, initialize_only: bool = False
    ) -> PredicateRegistry:
        """Validate the YAML before upserting definitions in a single query."""
        settings = RegistrySettings.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        definitions = settings.predicates
        if len({definition.name for definition in definitions}) != len(definitions):
            raise ValueError("Duplicate predicate names after normalization")
        if definitions:
            query = _WRITE_DEFINITIONS.format(
                assignment="ON CREATE SET" if initialize_only else "SET"
            )
            store.run(query, {"definitions": [item.graph_properties() for item in definitions]})
        return cls(store, settings.unknown_policy)

    def resolve_slot(
        self, entity: str, attribute: str, scope: Mapping[str, str] | None = None
    ) -> tuple[SlotKey, PredicateDefinition]:
        slot, definition, snapshot = self.prepare_slot(entity, attribute, scope)
        if snapshot is None:
            rows = self._store.run(_REGISTER_UNKNOWN, definition.graph_properties()).rows
            definition = PredicateDefinition.from_graph(rows[0])
            self._validate_scope(slot, definition)
        return slot, definition

    def prepare_slot(
        self, entity: str, attribute: str, scope: Mapping[str, str] | None = None
    ) -> tuple[SlotKey, PredicateDefinition, dict[str, object] | None]:
        """Read a definition or propose its creation in the caller's transaction."""
        slot = SlotKey.from_parts(entity, attribute, scope)
        rows = self._store.run(_LOOKUP, {"name": slot.attribute}).rows
        if rows:
            definition = PredicateDefinition.from_graph(rows[0][:7])
            snapshot = rows[0][7]
            if not isinstance(snapshot, dict):
                raise ValueError("Expected stored predicate properties")
        else:
            definition = self._resolve_unknown(slot)
            snapshot = None
        self._validate_scope(slot, definition)
        return slot, definition, snapshot

    @staticmethod
    def _validate_scope(slot: SlotKey, definition: PredicateDefinition) -> None:
        unsupported = {dimension for dimension, _ in slot.scope}.difference(
            definition.scope_dimensions
        )
        if unsupported:
            raise ValueError(
                f"Unsupported scope dimensions for {slot.attribute}: {sorted(unsupported)}"
            )

    def _resolve_unknown(self, slot: SlotKey) -> PredicateDefinition:
        if self._unknown_policy == "reject":
            raise UnknownPredicateError(slot.attribute)
        if self._unknown_policy == "ask":
            raise PredicateChoiceRequired(slot.attribute)
        default = PredicateDefinition(
            name=slot.attribute,
            cardinality="multi",
            value_type="string",
            normalizer="identity",
            scope_dimensions=(),
            refinement_comparator="none",
            default_policy_hints={},
        )
        self._validate_scope(slot, default)
        self._logger.warning(
            "Auto-registering unknown predicate %r as multi-valued", slot.attribute
        )
        return default

    def validate_claim_window(
        self, candidate: ClaimRecord, existing: Sequence[ClaimRecord]
    ) -> None:
        """Apply the registered cardinality to the candidate's canonical slot."""
        scope = json.loads(candidate.scope)
        if not isinstance(scope, dict):
            raise ValueError("Claim scope must be a JSON object")
        slot = SlotKey.from_parts(candidate.entity_id, candidate.predicate, scope)
        if (slot.entity, slot.attribute, slot.scope_json) != (
            candidate.entity_id,
            candidate.predicate,
            candidate.scope,
        ):
            raise ValueError("Claim slot must use the canonical SlotKey representation")
        _, definition = self.resolve_slot(slot.entity, slot.attribute, scope)
        validate_slot_window(candidate, existing, definition.cardinality)


def main() -> None:
    parser = argparse.ArgumentParser(description="Load a Meshno predicate registry into FalkorDB")
    parser.add_argument("path", type=Path, help="YAML file with predicate definitions")
    args = parser.parse_args()
    store = FalkorDBGraphStore(Settings.from_env())
    try:
        store.connect()
        apply_migrations(store)
        PredicateRegistry.from_yaml(store, args.path)
    finally:
        store.close()
    print(f"Loaded predicate definitions from {args.path}")


if __name__ == "__main__":
    main()
