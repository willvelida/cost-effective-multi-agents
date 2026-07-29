"""Environment and the one mapping that matters: a job to a router deployment."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from dotenv import load_dotenv

SRC_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_DIR = SRC_ROOT / "fixtures"

load_dotenv(SRC_ROOT / ".env")


class Role(str, Enum):
    SPEC = "spec"
    PRICE = "price"
    SCAM = "scam"


@dataclass(frozen=True)
class Settings:
    project_endpoint: str
    router_efficient: str
    router_balanced: str
    router_frontier: str

    @classmethod
    def from_env(cls) -> Settings:
        endpoint = os.environ.get("PROJECT_ENDPOINT", "").strip()
        if not endpoint:
            raise RuntimeError(
                "PROJECT_ENDPOINT is not set. Copy .env.example to .env and fill it "
                "from the Bicep outputs."
            )
        return cls(
            project_endpoint=endpoint,
            router_efficient=_env("ROUTER_EFFICIENT_DEPLOYMENT", "router-efficient"),
            router_balanced=_env("ROUTER_BALANCED_DEPLOYMENT", "router-balanced"),
            router_frontier=_env("ROUTER_FRONTIER_DEPLOYMENT", "router-frontier"),
        )

    def deployment_for(self, role: Role) -> str:
        return {
            Role.SPEC: self.router_efficient,
            Role.PRICE: self.router_balanced,
            Role.SCAM: self.router_frontier,
        }[role]


def _env(name: str, default: str) -> str:
    return os.environ.get(name, "").strip() or default
