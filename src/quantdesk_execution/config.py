"""Paths, secrets and the few settings that are not dollar limits.

Secrets are files under /run/secrets (core `FileSecrets`; names start `qd_`): the key pair of the policy's `env` (core
`read_broker_keys`) and the database password. Nothing is read from the environment for a secret and there is no
dotenv. The environment comes only from the owner's account policy; this package has no setting that could select
one (audit M1, #680: one key, no fallback).

Paths follow quantdesk-infra's contract: state under /data (read-write), owner controls under /control (mounted
read-write for execution: core's kill files and their lock live there; the api writes the owner's kills). Non-secret
settings come from environment variables with fixed defaults.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from pydantic import SecretStr
from quantdesk_core.config import FileSecrets
from quantdesk_core.errors import FailClosedError

from quantdesk_execution.lease.lease import holder_id


class ExecutionSecrets(FileSecrets):
    qd_execution_db_password: SecretStr
    qd_publish_key: SecretStr  # signs execution's calls to quantdesk-api (key id QD_API_KEY_ID)
    qd_engine_keys: SecretStr  # JSON {key id: {engine, key}}: the engines' machine keys for /v1/* (docs/engine-api.md)


@dataclass(frozen=True)
class Paths:
    data: Path = Path("/data")
    control: Path = Path("/control")
    auto_arm_decisions: Path | None = None  # root's decisions folder, mounted read-only (QD_AUTO_ARM_DECISIONS)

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
    def kill_root(self) -> Path:
        """Core's kill files: `<control>/ROOT` and `<control>/<engine>`, written by quantdesk-api."""
        return self.control

    @property
    def account_policy(self) -> Path:
        """The owner's account allow/deny file (core `AccountPolicy`), placed by the owner on the host."""
        return self.data / "policy" / "accounts.json"


@dataclass(frozen=True)
class Settings:
    account_ref: str
    engines: tuple[str, ...]
    holder: str
    market_data_url: str
    api_url: str
    api_key_id: str
    db_host: str
    db_name: str
    db_user: str
    internal_port: int
    proxy_url: str | None  # the egress proxy, passed explicitly (core clients ignore the environment)
    paths: Paths
    quiet_hours: str | None = None  # as given; read by `quiet.QuietHours.parse`, where anything unusable means none

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> Settings:
        """QD_ACCOUNT_REF has no default (rule 8: no default account): unset or blank refuses to start."""
        account_ref = environ.get("QD_ACCOUNT_REF", "")
        if not account_ref.strip():
            raise FailClosedError("ACCOUNT_REF_NOT_ALLOWED", "QD_ACCOUNT_REF is not set")
        return cls(
            account_ref=account_ref,
            engines=tuple(e for e in environ.get("QD_ENGINES", "gap_hunter,options_clone").split(",") if e),
            holder=holder_id(),  # never configurable: a shared holder name would share a fencing token (E11)
            market_data_url=environ.get("QD_MARKET_DATA_URL", "http://market-data:8081"),
            api_url=environ.get("QD_API_URL", "http://api:8000"),
            api_key_id=environ.get("QD_API_KEY_ID", "gateway-1"),
            db_host=environ.get("QD_DB_HOST", "postgres"),
            db_name=environ.get("QD_DB_NAME", "quantdesk"),
            db_user=environ.get("QD_DB_USER", "qd_execution"),
            internal_port=int(environ.get("QD_PORT", "8000")),
            proxy_url=environ.get("QD_PROXY_URL") or None,
            paths=paths_from(environ),
            quiet_hours=environ.get("QD_QUIET_HOURS"),
        )


def paths_from(environ: Mapping[str, str]) -> Paths:
    """The paths alone, for `health`, which needs no account."""
    decisions = environ.get("QD_AUTO_ARM_DECISIONS", "").strip()
    return Paths(
        Path(environ.get("QD_DATA", "/data")),
        Path(environ.get("QD_CONTROL", "/control")),
        Path(decisions) if decisions else None,  # no default: unset, no automatic arming is ever confirmed
    )


def environ() -> Mapping[str, str]:
    return dict(os.environ)
