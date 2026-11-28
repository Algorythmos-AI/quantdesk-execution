"""Paths, secrets and the few settings that are not dollar limits.

Secrets are files under /run/secrets (core `FileSecrets`; names start `qd_`): the live key pair and the database
password. Nothing is read from the environment for a secret and there is no dotenv. The environment is LIVE: core
defines no other, and this package has no setting that could select one (audit M1, #680: one key, no fallback).

Paths follow quantdesk-infra's contract: state under /data (read-write), owner controls under /control (read-only
here). Non-secret settings come from environment variables with fixed defaults.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from pydantic import SecretStr
from quantdesk_core.config import FileSecrets


class ExecutionSecrets(FileSecrets):
    qd_alpaca_live_key_id: SecretStr
    qd_alpaca_live_secret_key: SecretStr
    qd_execution_db_password: SecretStr


@dataclass(frozen=True)
class Paths:
    data: Path = Path("/data")
    control: Path = Path("/control")

    @property
    def journal(self) -> Path:
        return self.data / "journal" / "execution.jsonl"

    @property
    def trades(self) -> Path:
        return self.data / "trades"

    @property
    def latches(self) -> Path:
        return self.data / "latches"

    @property
    def armed_marker(self) -> Path:
        return self.data / "armed"

    @property
    def health(self) -> Path:
        return self.data / "health.json"

    @property
    def lock(self) -> Path:
        return self.data / "gateway.lock"

    @property
    def sockets(self) -> Path:
        return self.data / "intents"

    @property
    def kill_root(self) -> Path:
        return self.control / "kill"

    @property
    def arm_file(self) -> Path:
        return self.control / "arm.json"

    @property
    def account_policy(self) -> Path:
        return self.control / "accounts.json"


@dataclass(frozen=True)
class Settings:
    account_ref: str
    engines: tuple[str, ...]
    holder: str
    market_data_url: str
    db_host: str
    db_name: str
    db_user: str
    health_port: int
    paths: Paths

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> Settings:
        return cls(
            account_ref=environ.get("QD_ACCOUNT_REF", "live-main"),
            engines=tuple(e for e in environ.get("QD_ENGINES", "gap_hunter,options_clone").split(",") if e),
            holder=environ.get("QD_HOLDER", "execution"),
            market_data_url=environ.get("QD_MARKET_DATA_URL", "http://market-data:8200"),
            db_host=environ.get("QD_DB_HOST", "postgres"),
            db_name=environ.get("QD_DB_NAME", "quantdesk"),
            db_user=environ.get("QD_DB_USER", "qd_execution"),
            health_port=int(environ.get("QD_HEALTH_PORT", "8100")),
            paths=Paths(Path(environ.get("QD_DATA", "/data")), Path(environ.get("QD_CONTROL", "/control"))),
        )


def environ() -> Mapping[str, str]:
    return dict(os.environ)
