"""Telemetry setup, and the drill context that ties one whole run into one trace.

Everything the crew emits hangs off the root span opened here. The drill identity travels
as W3C baggage rather than as a function argument, so an agent or tool three levels down
can read it without anyone threading it through.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterator

from agent_framework.foundry import FoundryChatClient
from agent_framework.observability import (
    configure_otel_providers,
    create_metric_views,
    create_resource,
    enable_instrumentation,
    get_meter,
    get_tracer,
)
from azure.core.exceptions import ResourceNotFoundError
from azure.monitor.opentelemetry import configure_azure_monitor
from opentelemetry import baggage, context, metrics, trace
from opentelemetry.metrics import Counter, Histogram
from opentelemetry.processor.baggage import BaggageSpanProcessor
from opentelemetry.sdk.metrics.view import View

from gameday.config import flag

BAGGAGE_PREFIX = "drill."
METRIC_PREFIX = "game_day."

__all__ = [
    "configure",
    "drill_context",
    "drill_attributes",
    "flush",
    "get_tracer",
    "instruments",
]


def flush(timeout_ms: int = 15_000) -> None:
    """Ship whatever the exporters are still holding, before the process exits.

    The batch processors export on a timer. A short run can finish and exit inside that
    window, and the last drill of a batch then never arrives, which looks like a drill that
    silently failed rather than one that was still in a buffer.
    """
    for provider in (trace.get_tracer_provider(), metrics.get_meter_provider()):
        force_flush = getattr(provider, "force_flush", None)
        if force_flush is not None:
            force_flush(timeout_ms)


# demo: configure Azure Monitor OpenTelemetry
async def configure(client: FoundryChatClient, *, sensitive_data: bool) -> str:
    """Wire up exporters and switch on Agent Framework's instrumentation.

    Returns a one-line description of where the telemetry went, because the single easiest
    way to lose an hour on this stack is to run a clean drill that exported nothing.
    """
    otlp_endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()

    if otlp_endpoint or flag("ENABLE_CONSOLE_EXPORTERS"):
        configure_otel_providers(enable_sensitive_data=sensitive_data, views=_metric_views())
        destination = otlp_endpoint or "the console"
    else:
        # FoundryChatClient.configure_azure_monitor() would do this in one call, but it pins
        # views=create_metric_views() and forwards **kwargs, so passing our own is a TypeError.
        # Calling the exporter directly is the only way to keep the game_day metrics.
        try:
            connection_string = (
                await client.project_client.telemetry.get_application_insights_connection_string()
            )
        except ResourceNotFoundError:
            return "nowhere: the Foundry project has no Application Insights connection"

        configure_azure_monitor(
            connection_string=connection_string,
            resource=create_resource(),
            enable_live_metrics=True,
            views=_metric_views(),
        )
        destination = "Application Insights, via the Foundry project connection"

    # ENABLE_INSTRUMENTATION defaults to false. Without this the crew runs and emits nothing.
    enable_instrumentation(enable_sensitive_data=sensitive_data)

    if not _install_baggage_processor():
        return f"{destination}, but WITHOUT drill identity on spans (no SDK tracer provider)"
    return destination
# end demo


def _metric_views() -> list[View]:
    """Agent Framework's default views, with the sample's own instruments allowed through.

    `create_metric_views()` ends with `View(instrument_name="*", DropAggregation())`, so any
    instrument not called `agent_framework*` or `gen_ai*` is silently discarded. Without the
    view below, `game_day.tool.calls` is created, incremented, and never exported, and the
    anomaly query returns nothing with no error anywhere to explain why.
    """
    return [View(instrument_name=f"{METRIC_PREFIX}*"), *create_metric_views()]


# demo: propagate drill identity as baggage
@contextmanager
def drill_context(**entries: str) -> Iterator[None]:
    """Attach drill identity to the current context for the duration of the block.

    The BaggageSpanProcessor installed below copies these onto every span that starts
    while they are attached, which is what lets the KQL group a whole drill together.
    """
    ctx = context.get_current()
    for key, value in entries.items():
        ctx = baggage.set_baggage(f"{BAGGAGE_PREFIX}{key}", value, context=ctx)
    token = context.attach(ctx)
    try:
        yield
    finally:
        context.detach(token)


def _install_baggage_processor() -> bool:
    """Attach the processor that turns baggage into span attributes.

    Returns False when no SDK tracer provider was installed, which happens whenever nothing
    configured an exporter. Worth surfacing: the crew still runs, the spans still look fine
    locally, and every drill arrives in Application Insights with no drill id on it.
    """
    provider = trace.get_tracer_provider()
    add_span_processor = getattr(provider, "add_span_processor", None)
    if add_span_processor is None:
        return False
    add_span_processor(BaggageSpanProcessor(lambda key: key.startswith(BAGGAGE_PREFIX)))
    return True
# end demo


def drill_attributes() -> dict[str, str]:
    """The drill identity currently in baggage, as plain metric dimensions."""
    return {
        key: str(value)
        for key, value in baggage.get_all().items()
        if key.startswith(BAGGAGE_PREFIX)
    }


@dataclass(frozen=True)
class Instruments:
    tool_calls: Counter
    tool_throttles: Counter
    drill_duration: Histogram


@lru_cache(maxsize=1)
def instruments() -> Instruments:
    """Counters the framework does not provide.

    Token usage and operation duration already arrive as `gen_ai.client.token.usage` and
    `gen_ai.client.operation.duration`. Tool-call volume is the third signal the anomaly
    query needs, and that one is ours to count. Built lazily so the meter is the configured
    one rather than the no-op provider that exists before `configure` runs.
    """
    meter = get_meter()
    return Instruments(
        tool_calls=meter.create_counter(
            "game_day.tool.calls",
            unit="{call}",
            description="Tool invocations, counted per drill and per tool.",
        ),
        tool_throttles=meter.create_counter(
            "game_day.tool.throttles",
            unit="{call}",
            description="Tool invocations rejected by the rate limiter.",
        ),
        drill_duration=meter.create_histogram(
            "game_day.drill.duration",
            unit="s",
            description="Wall clock duration of a whole drill.",
        ),
    )
