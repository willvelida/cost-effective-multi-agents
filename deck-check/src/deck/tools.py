"""The two function tools the router factors into its routing decision.

Both are function tools, which the docs call out as routing to mid-tier models:
a structured tool call does not need a frontier model to produce.

Tool arguments arrive from a model and are treated as untrusted input. Every
argument is validated against a fixed allow-list before it reaches a lookup.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from azure.ai.projects.models import FunctionTool

from deck.fixtures import CONDITIONS, load_comparables, load_sellers

MAX_ARGUMENT_LENGTH = 128

COMPARABLES_TOOL = FunctionTool(
    name="lookup_comparables",
    description=(
        "Look up recent sold prices in AUD for a skateboard item by its brand-and-model "
        "key and condition. Use this before estimating whether an asking price is fair."
    ),
    parameters={
        "type": "object",
        "properties": {
            "item_key": {
                "type": "string",
                "description": (
                    "Lower-case, hyphenated brand and model, for example "
                    "'powell-peralta-flight' or 'bones-reds'."
                ),
            },
            "condition": {
                "type": "string",
                "enum": list(CONDITIONS),
                "description": "Condition band to price against.",
            },
        },
        "required": ["item_key", "condition"],
        "additionalProperties": False,
    },
    strict=True,
)

SELLER_HISTORY_TOOL = FunctionTool(
    name="lookup_seller_history",
    description=(
        "Look up a seller's account age, completed sales, dispute count and rating. "
        "Use this before judging whether a listing is trustworthy."
    ),
    parameters={
        "type": "object",
        "properties": {
            "seller_id": {
                "type": "string",
                "description": "Seller identifier from the listing, for example 'S014'.",
            },
        },
        "required": ["seller_id"],
        "additionalProperties": False,
    },
    strict=True,
)


def lookup_comparables(item_key: str, condition: str) -> dict[str, Any]:
    key = _clean(item_key).lower()
    band = _clean(condition).lower()
    if band not in CONDITIONS:
        return {"found": False, "reason": f"Unknown condition '{band}'."}

    entry = load_comparables().get(key)
    if entry is None:
        return {"found": False, "reason": f"No sales history for '{key}'."}

    stats = entry.get(band)
    if stats is None:
        return {"found": False, "reason": f"No {band} sales for '{key}'."}
    return {"found": True, "item_key": key, "condition": band, **stats}


def lookup_seller_history(seller_id: str) -> dict[str, Any]:
    key = _clean(seller_id).upper()
    seller = load_sellers().get(key)
    if seller is None:
        return {"found": False, "reason": f"No seller record for '{key}'."}
    return {"found": True, "seller_id": key, **seller}


TOOL_IMPLEMENTATIONS: dict[str, Callable[..., dict[str, Any]]] = {
    COMPARABLES_TOOL.name: lookup_comparables,
    SELLER_HISTORY_TOOL.name: lookup_seller_history,
}


def execute(name: str, arguments: str) -> str:
    """Run a requested tool call and return its result as JSON for the agent."""
    implementation = TOOL_IMPLEMENTATIONS.get(name)
    if implementation is None:
        return json.dumps({"found": False, "reason": f"Unknown tool '{name}'."})

    try:
        parsed = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        return json.dumps({"found": False, "reason": "Arguments were not valid JSON."})

    if not isinstance(parsed, dict):
        return json.dumps({"found": False, "reason": "Arguments were not a JSON object."})

    try:
        result = implementation(**parsed)
    except TypeError:
        return json.dumps({"found": False, "reason": f"Wrong arguments for '{name}'."})
    return json.dumps(result)


def _clean(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError("Expected a string argument.")
    return value.strip()[:MAX_ARGUMENT_LENGTH]
