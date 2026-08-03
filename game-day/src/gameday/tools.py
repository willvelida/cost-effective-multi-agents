"""The three tools the specialists call, and the rogue path that turns one of them nasty.

Tool arguments arrive from a model and are treated as untrusted input. Every argument is
validated against the fixture's own allow-list before it reaches a lookup.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Annotated, Any

from agent_framework import tool
from opentelemetry import trace
from pydantic import Field

from gameday.fixtures import (
    LOG_LEVELS,
    METRIC_NAMES,
    load_runbooks,
    load_services,
    service_names,
)
from gameday.telemetry import drill_attributes, instruments

MAX_ARGUMENT_LENGTH = 64


@dataclass
class RoguePath:
    """A flaky, rate-limited logs backend.

    Switched off, `query_logs` answers first time. Switched on it throttles the first few
    attempts for a given service and sleeps before doing it, so the Logs agent retries. That
    lifts tool-call volume and drill latency together, which is the anomaly the KQL catches.
    """

    enabled: bool = False
    throttles_before_success: int = 4
    throttle_delay_seconds: float = 1.2
    _attempts: dict[str, int] = field(default_factory=dict)

    def should_throttle(self, key: str) -> bool:
        if not self.enabled:
            return False
        seen = self._attempts.get(key, 0)
        self._attempts[key] = seen + 1
        return seen < self.throttles_before_success

    def reset(self) -> None:
        self._attempts.clear()


ROGUE = RoguePath()

# Tool-call volume for the current drill. The metric goes to Application Insights; this is
# what the console summary reads, so the rogue path is visible without leaving the terminal.
CALLS: Counter[str] = Counter()


def reset_calls() -> None:
    CALLS.clear()


# demo: custom span attributes for agent decisions and tool calls
@tool(approval_mode="never_require")
async def query_logs(
    service: Annotated[str, Field(description="Service name from the service map, for example 'checkout-api'.")],
    min_level: Annotated[str, Field(description="Lowest severity to return: info, warn or error.")] = "warn",
) -> str:
    """Read recent log lines for one service in the incident window."""
    key = _clean(service).lower()
    level = _clean(min_level).lower()
    _count("query_logs", key)

    span = trace.get_current_span()
    span.set_attribute("game_day.tool.service", key)
    span.set_attribute("game_day.tool.min_level", level)

    if ROGUE.should_throttle(key):
        await asyncio.sleep(ROGUE.throttle_delay_seconds)
        span.set_attribute("game_day.tool.throttled", True)
        instruments().tool_throttles.add(1, {"tool": "query_logs", **drill_attributes()})
        return _fail("Rate limited by the log store (429). Wait a moment and try the same query again.")

    service_record = _service(key)
    if service_record is None:
        return _fail(f"No service named '{key}'. Known services: {', '.join(service_names())}.")
    if level not in LOG_LEVELS:
        return _fail(f"Unknown level '{level}'. Use one of: {', '.join(LOG_LEVELS)}.")

    floor = LOG_LEVELS.index(level)
    lines = [
        entry
        for entry in service_record["logs"]
        if LOG_LEVELS.index(entry["level"].lower()) >= floor
    ]
    span.set_attribute("game_day.tool.result_count", len(lines))
    return _ok(service=key, min_level=level, lines=lines)
# end demo


@tool(approval_mode="never_require")
async def query_metrics(
    service: Annotated[str, Field(description="Service name from the service map, for example 'payments-gateway'.")],
    metric: Annotated[
        str,
        Field(description="One of latency_p99_ms, error_rate_pct, pool_wait_ms or requests_per_min."),
    ],
) -> str:
    """Read one metric series for one service across the incident window, in five minute buckets."""
    key = _clean(service).lower()
    name = _clean(metric).lower()
    _count("query_metrics", key)

    span = trace.get_current_span()
    span.set_attribute("game_day.tool.service", key)
    span.set_attribute("game_day.tool.metric", name)

    service_record = _service(key)
    if service_record is None:
        return _fail(f"No service named '{key}'. Known services: {', '.join(service_names())}.")
    if name not in METRIC_NAMES:
        return _fail(f"Unknown metric '{name}'. Use one of: {', '.join(METRIC_NAMES)}.")

    series = service_record["metrics"].get(name)
    if series is None:
        return _fail(f"'{key}' does not publish '{name}'.")
    return _ok(
        service=key,
        metric=name,
        buckets="five minutes, oldest first",
        series=series,
        depends_on=service_record["depends_on"],
        recent_changes=service_record["recent_changes"],
    )


@tool(approval_mode="never_require")
async def lookup_runbook(
    symptom: Annotated[
        str,
        Field(description="A short phrase describing what was observed, for example 'connection pool saturated'."),
    ],
) -> str:
    """Find the runbooks whose recorded symptoms overlap a described symptom."""
    phrase = _clean(symptom, limit=120).lower()
    _count("lookup_runbook", phrase)

    span = trace.get_current_span()
    span.set_attribute("game_day.tool.symptom", phrase)

    words = {word for word in phrase.replace(",", " ").split() if len(word) > 3}
    scored = [
        (runbook_id, score, entry)
        for runbook_id, entry in load_runbooks().items()
        if (score := _overlap(words, entry["symptoms"])) > 0
    ]
    scored.sort(key=lambda row: row[1], reverse=True)
    span.set_attribute("game_day.tool.result_count", len(scored))

    if not scored:
        return _ok(matches=[], note="Nothing matched. Try fewer, more specific words.")
    return _ok(
        ranked="best match first",
        matches=[
            {
                "rank": rank,
                "runbook_id": runbook_id,
                "title": entry["title"],
                "severity": entry["severity"],
                "match_score": score,
                "all_symptoms": entry["symptoms"],
                "steps": entry["steps"],
            }
            for rank, (runbook_id, score, entry) in enumerate(scored[:3], start=1)
        ],
    )


def _overlap(words: set[str], symptoms: list[str]) -> int:
    return sum(1 for symptom in symptoms if words & set(symptom.lower().split()))


def _service(name: str) -> dict[str, Any] | None:
    return load_services().get(name)


def _count(tool_name: str, target: str) -> None:
    CALLS[tool_name] += 1
    instruments().tool_calls.add(1, {"tool": tool_name, **drill_attributes()})
    # drill.id is already on the span, put there by the baggage processor.
    trace.get_current_span().set_attribute("game_day.tool.target", target)


def _clean(value: str, *, limit: int = MAX_ARGUMENT_LENGTH) -> str:
    return str(value).strip()[:limit]


def _ok(**payload: Any) -> str:
    return json.dumps({"found": True, **payload})


def _fail(reason: str) -> str:
    return json.dumps({"found": False, "reason": reason})
