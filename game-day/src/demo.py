"""Run an incident drill and watch the whole thing arrive as one trace.

    python demo.py                       one clean drill
    python demo.py --rogue               one drill with the flaky logs tool
    python demo.py --batch 6 --rogue     a batch, which is what the anomaly query needs
    python demo.py --list                the scenarios you can run
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import textwrap

from agent_framework.foundry import FoundryChatClient
from azure.identity.aio import AzureCliCredential

from gameday import telemetry
from gameday.agents import open_crew
from gameday.commander import Drill, run_drill
from gameday.config import Settings

# Agents write arrows, dashes and the odd degree sign. A Windows console defaults to cp1252,
# which cannot encode them, and the UnicodeEncodeError kills the run mid-batch.
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")

SCENARIOS: dict[str, tuple[str, str]] = {
    "checkout latency spike": (
        "checkout-api",
        "p99 up roughly twentyfold since 09:25, error rate climbing past 15 percent, "
        "request volume flat then falling, checkout reporting upstream timeouts",
    ),
    "payment failures": (
        "payments-gateway",
        "acquire timeouts in the payment path, waiters climbing, no change in traffic",
    ),
    "cart slowdown": (
        "cart-service",
        "shoppers reporting a slow basket, no error rate change, no recent deploy",
    ),
}

DEFAULT_SCENARIO = "checkout latency spike"


async def main() -> int:
    args = _parse_args()

    if args.list:
        for name, (service, symptoms) in SCENARIOS.items():
            print(f"{name}\n  entry point  {service}\n  symptoms     {symptoms}\n")
        return 0

    scenario = args.scenario or DEFAULT_SCENARIO
    service, symptoms = SCENARIOS.get(scenario, (args.service, args.symptoms))
    if not service:
        print(
            f"'{scenario}' is not a preset scenario, so it needs --service and --symptoms.",
            file=sys.stderr,
        )
        return 2

    settings = Settings.from_env()

    async with AzureCliCredential() as credential:
        chat_client = FoundryChatClient(
            project_endpoint=settings.project_endpoint,
            model=settings.chat_deployment,
            credential=credential,
        )
        destination = await telemetry.configure(
            chat_client, sensitive_data=settings.sensitive_data
        )
        print(f"telemetry -> {destination}\n")

        async with open_crew(settings, credential, chat_client=chat_client) as crew:
            drills = []
            for index in range(args.batch):
                drill = await run_drill(
                    crew,
                    scenario=scenario,
                    service=service,
                    symptoms=symptoms,
                    rogue=args.rogue,
                )
                drills.append(drill)
                _print_drill(drill, verbose=args.batch == 1, index=index + 1)

    telemetry.flush()

    if args.batch > 1:
        _print_batch_summary(drills)
    return 0


def _print_drill(drill: Drill, *, verbose: bool, index: int) -> None:
    print(
        f"[{index}] {drill.incident_id}  {drill.scenario:<26} {drill.mode:<7} "
        f"{drill.severity:<8} {drill.duration_s:5.1f} s  drill {drill.drill_id}"
    )
    for finding in drill.findings:
        marker = "!" if finding.error else " "
        print(
            f"  {marker} {finding.role.value:<9} {finding.latency_ms / 1000:5.1f} s  "
            f"{finding.summary}"
        )
    print(f"    commander  routed to {drill.routed_model}")

    calls = "  ".join(f"{name} {count}" for name, count in sorted(drill.tool_calls.items()))
    print(f"    tool calls  {calls or 'none'}    total {sum(drill.tool_calls.values())}")

    if verbose and drill.report:
        print()
        print(textwrap.indent(drill.report, "    "))
    print()


def _print_batch_summary(drills: list[Drill]) -> None:
    total_calls = sum(sum(drill.tool_calls.values()) for drill in drills)
    slowest = max(drill.duration_s for drill in drills)
    print("=" * 74)
    print(f"{len(drills)} drills    {total_calls} tool calls    slowest {slowest:.1f} s")
    print(
        "Give Application Insights a few minutes, then run queries/anomaly.kql "
        "against the workspace."
    )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", nargs="?", help="Scenario name. See --list.")
    parser.add_argument("--service", help="Entry point service, for a scenario of your own.")
    parser.add_argument("--symptoms", help="Reported symptoms, for a scenario of your own.")
    parser.add_argument(
        "--rogue",
        action="store_true",
        help="Rate limit the logs tool so the Logs agent retries and the drill spikes.",
    )
    parser.add_argument(
        "--batch",
        type=int,
        default=1,
        help="Run this many drills back to back. Anomaly detection needs a series.",
    )
    parser.add_argument("--list", action="store_true", help="Show the preset scenarios.")
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
