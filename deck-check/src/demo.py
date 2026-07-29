"""Ask a question, watch it get delegated, watch model router pick a model.

    python demo.py            # six buyer questions
    python demo.py --chat     # type your own
    python demo.py --chat --listing L04

Two levels of routing. This repo picks the agent, which is domain logic. Model router
picks the model for every request each agent makes, which is the part you no longer
write. Four agents, three router deployments, zero routing code.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter

from azure.ai.projects import AIProjectClient
from azure.identity import DefaultAzureCredential
from openai import OpenAI

from deck.agents import ensure_agents, ensure_triage, parse_route
from deck.config import Role, Settings
from deck.fixtures import Listing, load_listings, load_questions
from deck.runner import Turn, ask, build_prompt, new_conversation

# Two of each job, so triage has to actually discriminate.
DEFAULT_PICKS = ("Q01", "Q07", "Q09", "Q11", "Q13", "Q14")

# What each job needs, so the console shows when routing lands somewhere unexpected.
EXPECTED_TIER = {"spec": "basic", "price": "medium", "scam": "frontier"}

HELP = """\
Ask anything about the current listing. Triage decides which specialist answers.

  :listings        show the listings you can ask about
  :listing <id>    switch to another listing
  :help            this message
  :quit            end the session
"""


def tier_of(model: str) -> str:
    """Which capability tier the router landed on, by model family."""
    if "-nano" in model:
        return "basic"
    if "-mini" in model:
        return "medium"
    return "frontier"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chat", action="store_true", help="Interactive session.")
    parser.add_argument("--listing", default="L01", help="Listing to start on.")
    parser.add_argument("--limit", type=int, help="Questions to run in batch mode.")
    args = parser.parse_args(argv)

    # Model output contains typographic characters the Windows console cannot encode.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    settings = Settings.from_env()
    listings = load_listings()
    if args.listing not in listings:
        print(f"Unknown listing {args.listing}. Available: {', '.join(listings)}")
        return 1

    with DefaultAzureCredential() as credential:
        project = AIProjectClient(endpoint=settings.project_endpoint, credential=credential)
        client = project.get_openai_client()
        triage_agent = ensure_triage(project, settings.router_efficient)
        specialists = ensure_agents(project, settings)

        print("Deck Check: multi-agent routing")
        print("=" * 74)
        print(f"{'triage':<8} -> {settings.router_efficient:<20} Cost mode, classification only")
        for role, mode in ((Role.SPEC, "Cost"), (Role.PRICE, "Balanced"), (Role.SCAM, "Quality")):
            print(
                f"{role.value:<8} -> {settings.deployment_for(role):<20} {mode} mode, "
                f"needs {EXPECTED_TIER[role.value]}"
            )

        turns: list[Turn] = []
        if args.chat:
            _chat(client, settings, triage_agent, specialists, listings, args.listing, turns)
        else:
            _batch(client, settings, triage_agent, specialists, listings, args.limit, turns)

        _print_summary(turns)

    return 0


def _batch(
    client: OpenAI,
    settings: Settings,
    triage_agent: str,
    specialists: dict[Role, str],
    listings: dict[str, Listing],
    limit: int | None,
    turns: list[Turn],
) -> None:
    by_id = {question.id: question for question in load_questions()}
    picks = [by_id[qid] for qid in DEFAULT_PICKS if qid in by_id]
    if limit:
        picks = picks[:limit]

    for index, question in enumerate(picks, start=1):
        listing = listings[question.listing_id]
        print()
        print(f'[{index}] "{question.text}"   ({listing.id})')
        _handle(client, settings, triage_agent, specialists, listing, question.text, turns)


def _chat(
    client: OpenAI,
    settings: Settings,
    triage_agent: str,
    specialists: dict[Role, str],
    listings: dict[str, Listing],
    listing_id: str,
    turns: list[Turn],
) -> None:
    listing = listings[listing_id]
    print()
    print(HELP)
    print(_listing_line(listing))

    while True:
        try:
            text = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return

        if not text:
            continue

        if text.startswith(":"):
            command, _, argument = text[1:].partition(" ")
            command = command.lower()
            if command in {"quit", "q", "exit"}:
                return
            if command == "help":
                print(HELP)
            elif command == "listings":
                for candidate in listings.values():
                    print(f"  {_listing_line(candidate)}")
            elif command == "listing":
                chosen = listings.get(argument.strip().upper())
                if chosen is None:
                    print(f"  Unknown listing. Try one of: {', '.join(listings)}")
                else:
                    listing = chosen
                    print(f"  now asking about {_listing_line(listing)}")
            else:
                print(f"  Unknown command :{command}. Try :help")
            continue

        _handle(client, settings, triage_agent, specialists, listing, text, turns)


def _handle(
    client: OpenAI,
    settings: Settings,
    triage_agent: str,
    specialists: dict[Role, str],
    listing: Listing,
    text: str,
    turns: list[Turn],
) -> None:
    """One buyer question: triage delegates, then the specialist answers."""
    triage = ask(
        client,
        agent=triage_agent,
        deployment=settings.router_efficient,
        conversation_id=new_conversation(client),
        prompt=f"Buyer question: {text}",
        label=text[:40],
        role="triage",
    )

    routed = parse_route(triage.output_text)
    note = "" if routed else f"  (could not parse {triage.output_text.strip()[:20]!r}, defaulted)"
    routed = routed or Role.SPEC
    print(
        f"    triage    {triage.answering_model:<26} -> {routed.value:<6}"
        f" {triage.latency_ms / 1000:>5.1f} s{note}"
    )

    # A fresh conversation each time. The listing is in every prompt, so nothing is
    # lost, and it keeps history from inflating the router's complexity estimate.
    work = ask(
        client,
        agent=specialists[routed],
        deployment=settings.deployment_for(routed),
        conversation_id=new_conversation(client),
        prompt=build_prompt(listing, text),
        label=text[:40],
        role=routed.value,
    )

    tier = tier_of(work.answering_model)
    wanted = EXPECTED_TIER[routed.value]
    tools = f"   tool: {', '.join(work.tool_calls)}" if work.tool_calls else ""
    print(
        f"    {routed.value:<9} {work.answering_model:<26}    {tier:<9}"
        f" {work.latency_ms / 1000:>5.1f} s"
        f"{'' if tier == wanted else f'  (needs {wanted})'}{tools}"
    )

    if work.error:
        print(f"    ERROR     {work.error}")
    else:
        for line in work.output_text.strip().splitlines():
            if line.strip():
                print(f"    > {line.strip()}")

    turns.extend([triage, work])


def _listing_line(listing: Listing) -> str:
    return (
        f"{listing.id}  {listing.brand} {listing.model}, "
        f"{listing.condition}, {listing.price_aud} AUD"
    )


def _print_summary(turns: list[Turn]) -> None:
    if not turns:
        return

    grouped: dict[str, tuple[str, Counter[str]]] = {}
    for turn in turns:
        _, counter = grouped.setdefault(turn.role, (turn.deployment, Counter()))
        counter.update(turn.models)

    print()
    print("Which model served which agent")
    print("=" * 74)
    for role in ("triage", "spec", "price", "scam"):
        if role not in grouped:
            continue
        deployment, counter = grouped[role]
        print(f"{role:<8} {deployment}")
        for model, count in counter.most_common():
            print(f"         {count:>3}  {model:<28} {tier_of(model)}")

    questions = sum(1 for turn in turns if turn.role != "triage")
    print()
    print(f"{questions} questions, {sum(len(turn.requests) for turn in turns)} requests")


if __name__ == "__main__":
    sys.exit(main())
