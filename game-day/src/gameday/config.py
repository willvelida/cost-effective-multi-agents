"""Environment, the crew's roles, and where the fixtures live."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from dotenv import load_dotenv

SRC_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = SRC_ROOT / "data"
QUERIES_DIR = SRC_ROOT / "queries"

load_dotenv(SRC_ROOT / ".env")


class Role(str, Enum):
    LOGS = "logs"
    METRICS = "metrics"
    RUNBOOK = "runbook"


@dataclass(frozen=True)
class Settings:
    project_endpoint: str
    chat_deployment: str
    router_deployment: str
    sensitive_data: bool

    @classmethod
    def from_env(cls) -> Settings:
        endpoint = os.environ.get("FOUNDRY_PROJECT_ENDPOINT", "").strip()
        if not endpoint:
            raise RuntimeError(
                "FOUNDRY_PROJECT_ENDPOINT is not set. Copy .env.example to .env and fill it "
                "from the Bicep outputs."
            )
        return cls(
            project_endpoint=endpoint,
            chat_deployment=_env("FOUNDRY_MODEL", "gpt-5-mini"),
            router_deployment=_env("ROUTER_DEPLOYMENT_NAME", "model-router"),
            sensitive_data=flag("ENABLE_SENSITIVE_DATA"),
        )


def flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def _env(name: str, default: str) -> str:
    return os.environ.get(name, "").strip() or default
