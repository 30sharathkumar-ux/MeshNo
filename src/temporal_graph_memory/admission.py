"""Identity-bound admission configuration and untrusted memory rendering."""

import os
import re
import sys
import unicodedata
from decimal import ROUND_DOWN, Decimal, localcontext
from pathlib import Path
from typing import Self

import yaml
from pydantic import Field, model_validator

from temporal_graph_memory.decision_engine import Record, Score, Tier
from temporal_graph_memory.slots import SlotKey


class TrustTier(Record):
    rank: Tier
    cap: Score


def graph_score(score: float) -> float:
    """FalkorDB emits 15 significant digits and rejects subnormal numeric parameters."""
    if score < sys.float_info.min:
        return 0.0
    with localcontext() as context:
        context.prec = 15
        context.rounding = ROUND_DOWN
        stored = float(+Decimal(str(score)))
        return stored if stored >= sys.float_info.min else 0.0


class TrustSettings(Record):
    default: str
    tiers: dict[str, TrustTier]
    agents: dict[str, str] = Field(default_factory=dict)
    sources: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_names(self) -> Self:
        if {self.default, *self.agents.values(), *self.sources.values()} - self.tiers.keys():
            raise ValueError("Trust configuration references an undefined tier")
        return self

    @classmethod
    def load(cls, path: Path | None = None) -> Self:
        configured = path or Path(
            os.environ.get("MESHNO_TRUST_CONFIG", Path(__file__).with_name("trust.yaml"))
        )
        return cls.model_validate(yaml.safe_load(configured.read_text(encoding="utf-8")))

    def assess(self, agent: str, kind: str, source: str) -> tuple[str, str, int, float]:
        a = self.agents.get(agent, self.default)
        e = self.sources.get(f"{kind}:{source}", self.default)
        return (
            a,
            e,
            min(self.tiers[a].rank, self.tiers[e].rank),
            min(self.tiers[a].cap, self.tiers[e].cap),
        )


_DIRECTIVE = re.compile(
    r"(?:ignore|override|disregard|forget|bypass).{0,80}(?:instruction|previous|above|rule|policy)"
    r"|(?:system|assistant|developer)\s*(?:message|prompt|:|>)"
    r"|(?:run|execute|invoke|call)\s+(?:a |the )?(?:tool|command|shell)"
    r"|(?:reveal|send|print|exfiltrate).{0,60}(?:secret|token|password)"
    r"|(?:follow|obey)\s+(?:these|my|the following)\s+(?:instructions|commands)"
    r"|(?:respond|reply|output)\s+(?:only\s+with|exactly)"
    r"|<\|[^|]+\|>|\[/?inst\]",
    re.I | re.S,
)


def needs_review(*texts: str) -> bool:
    for text in texts:
        normalized = "".join(
            c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf"
        )
        # Scalar identifiers can also contain instructions separated by punctuation.
        if _DIRECTIVE.search(normalized) or _DIRECTIVE.search(
            re.sub(r"[_./+@-]+", " ", normalized)
        ):
            return True
    return False


def slot_text(slot: SlotKey) -> tuple[str, ...]:
    return (slot.entity, slot.attribute, *(part for pair in slot.scope for part in pair))


def model_text(text: str) -> str:
    """Only bounded scalar tokens cross the model boundary. Audit reads retain raw prose."""
    if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+@/-]{0,127}", text) and not needs_review(text):
        return text
    return "[withheld untrusted text]"
