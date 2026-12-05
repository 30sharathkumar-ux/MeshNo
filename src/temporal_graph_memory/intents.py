"""Rules-first recall routing. All relative dates use the caller's UTC clock."""

import re
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol

from pydantic import model_validator

from temporal_graph_memory.decision_engine import Record


class Route(Record):
    intent: Literal["NOW", "AS_OF", "WHY_CHANGED", "CONFLICTS"]
    at: int | None = None

    @model_validator(mode="after")
    def require_date(self) -> "Route":
        if self.intent == "AS_OF" and self.at is None:
            raise ValueError("AS_OF needs an effective date")
        if self.intent == "NOW" and self.at is not None:
            raise ValueError("NOW uses the current time")
        return self


class IntentClassifier(Protocol):
    def classify(self, question: str) -> str:
        """Return a JSON Route for an otherwise unrecognized question."""
        ...


def route(question: str, now: int, classifier: IntentClassifier | None = None) -> Route:
    q = question.casefold()
    match = re.search(
        r"\b(\d{4}-\d{2}(?:-\d{2})?)(?:t(\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:z|[+-]\d{2}:\d{2})?))?\b",
        q,
    )
    at = None
    if match:
        text = match.group(0).upper()
        if len(text) == 7:
            text += "-01"
        date = datetime.fromisoformat(text)
        at = int((date if date.tzinfo else date.replace(tzinfo=UTC)).timestamp() * 1000)
    elif re.search(r"\b(yesterday|today)\b", q):
        date = datetime.fromtimestamp(now / 1000, UTC).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        if "yesterday" in q:
            date -= timedelta(days=1)
        at = int(date.timestamp() * 1000)
    if re.search(r"\b(why|explain|history|timeline|what changed)\b", q):
        return Route(intent="WHY_CHANGED", at=at)
    if re.search(r"\b(conflicts?|contradictions?|contested|disputes?|disagreements?)\b", q):
        return Route(intent="CONFLICTS", at=at)
    if at is not None:
        return Route(intent="AS_OF", at=at)
    if re.search(r"\bas[ -]of\b", q):
        raise ValueError("Supply an ISO date or an explicit AS_OF timestamp")
    if classifier and not re.search(r"\b(now|current|currently|latest)\b", q):
        try:
            return Route.model_validate_json(classifier.classify(question), strict=True)
        except (ValueError, OSError):
            pass
    return Route(intent="NOW")
