"""Fixture loading. Six listings, hand written so they read in a diff."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from deck.config import FIXTURES_DIR, Role

CONDITIONS = ("mint", "good", "fair", "worn")


@dataclass(frozen=True)
class Listing:
    id: str
    brand: str
    model: str
    width_in: float
    length_in: float
    wheelbase_in: float
    condition: str
    price_aud: int
    photo: str
    seller_id: str
    posted_days_ago: int
    description: str

    def as_prompt_block(self) -> str:
        """The listing as a buyer sees it. Nothing is pre-extracted for the agent."""
        return "\n".join(
            [
                f"Listing {self.id}",
                f"Brand: {self.brand}",
                f"Model: {self.model}",
                f"Width: {self.width_in} in",
                f"Length: {self.length_in} in",
                f"Wheelbase: {self.wheelbase_in} in",
                f"Condition stated by seller: {self.condition}",
                f"Asking price: {self.price_aud} AUD",
                f"Photo: {self.photo}",
                f"Seller: {self.seller_id}",
                f"Posted: {self.posted_days_ago} days ago",
                f"Description: {self.description}",
            ]
        )


@dataclass(frozen=True)
class Question:
    id: str
    role: Role
    listing_id: str
    text: str


@lru_cache(maxsize=1)
def load_listings() -> dict[str, Listing]:
    raw = _read("listings.json")
    return {
        listing_id: Listing(
            id=listing_id,
            **{key: value for key, value in fields.items() if key != "seeded_scam"},
        )
        for listing_id, fields in raw.items()
    }


@lru_cache(maxsize=1)
def load_questions() -> tuple[Question, ...]:
    return tuple(
        Question(
            id=row["id"],
            role=Role(row["role"]),
            listing_id=row["listing_id"],
            text=row["text"],
        )
        for row in _read("questions.json")["questions"]
    )


@lru_cache(maxsize=1)
def load_comparables() -> dict[str, dict[str, dict[str, Any]]]:
    return _read("comparables.json")


@lru_cache(maxsize=1)
def load_sellers() -> dict[str, dict[str, Any]]:
    return _read("sellers.json")


def _read(name: str) -> Any:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))
