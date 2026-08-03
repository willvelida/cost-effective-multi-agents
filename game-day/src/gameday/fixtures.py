"""Fixture loading. An invented service map and runbook catalog, so no real systems are touched."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

from gameday.config import DATA_DIR

LOG_LEVELS = ("info", "warn", "error")
METRIC_NAMES = ("latency_p99_ms", "error_rate_pct", "pool_wait_ms", "requests_per_min")


@lru_cache(maxsize=1)
def load_services() -> dict[str, Any]:
    return _read("service-map.json")["services"]


@lru_cache(maxsize=1)
def load_runbooks() -> dict[str, Any]:
    return _read("runbooks.json")["runbooks"]


def service_names() -> tuple[str, ...]:
    return tuple(load_services())


def _read(name: str) -> dict[str, Any]:
    with (DATA_DIR / name).open(encoding="utf-8") as handle:
        return json.load(handle)
