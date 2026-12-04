"""Canonical slot identity and the scope representation stored on claims."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass


def canonical_text(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Slot components must be strings")
    canonical = " ".join(value.casefold().split())
    if not canonical:
        raise ValueError("Slot components must not be blank")
    return canonical


@dataclass(frozen=True, slots=True)
class SlotKey:
    entity: str
    attribute: str
    scope: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        scope: dict[str, str] = {}
        for dimension, value in self.scope:
            dimension = canonical_text(dimension)
            if dimension in scope:
                raise ValueError(f"Duplicate scope dimension: {dimension}")
            scope[dimension] = canonical_text(value)
        object.__setattr__(self, "entity", canonical_text(self.entity))
        object.__setattr__(self, "attribute", canonical_text(self.attribute))
        object.__setattr__(self, "scope", tuple(sorted(scope.items())))

    @classmethod
    def from_parts(
        cls, entity: str, attribute: str, scope: Mapping[str, str] | None = None
    ) -> SlotKey:
        return cls(entity, attribute, tuple(scope.items()) if scope is not None else ())

    @property
    def scope_json(self) -> str:
        return json.dumps(dict(self.scope), separators=(",", ":"))
