"""D-032 (QD-DEC-0005), execution PR 7a: the environment is the owner's policy's, and only the policy's.

- `build` takes the env from the policy file: its trading host, its key pair (core's `read_broker_keys`), the pages'
  env word, the gateway's arming and guard checks and the snapshot's `env`. No setting or environment variable
  selects it, and `QD_ACCOUNT_REF` must be the policy's one account.
- An arming record for the other env is refused (ENV_MISMATCH), at arming and at every entry.
- Nothing outside the wiring names an environment, and nothing compares one (design 6.5)."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from quantdesk_core import contracts, sanitise
from quantdesk_core.config import ConfigError, Environment, Host, base_url_for
from quantdesk_core.errors import FailClosedError
from quantdesk_core.safety import AccountPolicy

from doubles.fake_broker import ACCOUNT
from doubles.rig import Rig
from quantdesk_execution import runtime
from quantdesk_execution.broker.alpaca import AlpacaBroker
from quantdesk_execution.config import ExecutionSecrets, Settings

SRC = Path(__file__).resolve().parents[2] / "src" / "quantdesk_execution"
PAPER_NUMBER = "PA0000000042"  # made up, with the broker's paper prefix
LAB = "PA3VG00001"  # made up: an account the owner's policy denies


def _policy_file(tmp_path: Path, env: str, number: str, ref: str = "desk-main") -> None:
    p = tmp_path / "policy" / "accounts.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"env": env, "allow": {ref: number}, "deny": [LAB]}))


def _build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: str, number: str, environ: dict[str, str] | None = None
) -> tuple[Any, Any, list[Any]]:
    _policy_file(tmp_path, env, number)
    asked: list[Any] = []

    def keys(e: Environment) -> tuple[SecretStr, SecretStr]:
        asked.append(e)
        return SecretStr("k"), SecretStr("k")

    secrets = type("S", (), {"qd_execution_db_password": SecretStr("x"), "qd_publish_key": SecretStr("x")})()
    monkeypatch.setattr(ExecutionSecrets, "load", classmethod(lambda _c: secrets))
    monkeypatch.setattr(runtime, "read_broker_keys", keys)
    monkeypatch.setattr(runtime, "Alerts", None)  # no pager: logged, entries off; nothing here pages
    settings = Settings.from_environ(
        {"QD_DATA": str(tmp_path), "QD_CONTROL": str(tmp_path), "QD_ACCOUNT_REF": "desk-main", **(environ or {})}
    )
    gw, broker, _s, pages = runtime.build(settings, {"QD_LIVE": "false", **(environ or {})})
    return gw, broker, [asked, pages]


@pytest.mark.parametrize(("env", "number"), [("paper", PAPER_NUMBER), ("live", ACCOUNT)])
def test_d032_paper_policy_builds_paper_host_and_reads_paper_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: str, number: str
) -> None:
    gw, broker, (asked, pages) = _build(tmp_path, monkeypatch, env, number)
    want = Environment(env)
    assert asked == [want]  # core reads that env's pair, and refuses if the other env's is also usable
    assert broker.env is want and broker.base == base_url_for(want, Host.TRADING)
    assert gw.env is want and pages.env is want


def test_d032_live_policy_unchanged_hosts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, broker, _ = _build(tmp_path, monkeypatch, "live", ACCOUNT)
    assert broker.base == "https://api.alpaca.markets"


def test_d032_env_comes_from_policy_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = {"QD_ENV": "live", "QD_ENVIRONMENT": "live", "QD_PAPER": "false", "APCA_API_BASE_URL": "https://x.test"}
    for k, v in other.items():
        monkeypatch.setenv(k, v)
    gw, broker, (asked, _) = _build(tmp_path, monkeypatch, "paper", PAPER_NUMBER, other)
    assert asked == [Environment.PAPER] and broker.env is Environment.PAPER and gw.env is Environment.PAPER
    assert not {f for f in Settings.__dataclass_fields__ if "env" in f.lower()}  # no setting names one


@pytest.mark.parametrize("ref", ["live-main", "desk-other"])
def test_d032_account_ref_required_and_equal_to_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ref: str
) -> None:
    with pytest.raises(FailClosedError) as e:
        _build(tmp_path, monkeypatch, "paper", PAPER_NUMBER, {"QD_ACCOUNT_REF": ref})
    assert e.value.codes == ("ACCOUNT_REF_NOT_ALLOWED",)


def test_d032_absent_or_two_key_pairs_refuse_to_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(_e: Environment) -> tuple[SecretStr, SecretStr]:
        raise ConfigError(["BROKER_KEY_AMBIGUOUS"])

    _policy_file(tmp_path, "paper", PAPER_NUMBER)
    monkeypatch.setattr(ExecutionSecrets, "load", classmethod(lambda _c: object()))
    monkeypatch.setattr(runtime, "read_broker_keys", refuse)
    s = Settings.from_environ({"QD_DATA": str(tmp_path), "QD_CONTROL": str(tmp_path), "QD_ACCOUNT_REF": "desk-main"})
    with pytest.raises(FailClosedError) as e:
        runtime.build(s, {"QD_LIVE": "false"})
    assert e.value.codes == ("BROKER_KEY_AMBIGUOUS",)


# ---- the gateway: arming, entries and the snapshot ---------------------------------------------------------------
def _paper_rig(tmp_path: Path) -> Rig:
    r = Rig(tmp_path)
    r.b.account_number = PAPER_NUMBER
    r.policy = AccountPolicy(
        env=Environment.PAPER, account_ref="live-main", account_number=PAPER_NUMBER, deny=frozenset({LAB})
    )
    r.build()
    r.verify_pager()
    return r


def test_d032_arming_env_must_equal_the_policys(tmp_path: Path) -> None:
    r = _paper_rig(tmp_path)
    r.arm(env="live")  # a live arming record against the paper policy
    assert not r.gw.armed() and "ENV_MISMATCH" in r.gw.arm_refused
    r.arm(env="paper")
    assert r.gw.armed()


def test_d032_a_live_policy_refuses_a_paper_arming_record(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm(env="paper")
    assert not r.gw.armed() and "ENV_MISMATCH" in r.gw.arm_refused


def test_d032_snapshot_carries_env(tmp_path: Path) -> None:
    for r, want in ((Rig(tmp_path / "l"), "live"), (_paper_rig(tmp_path / "p"), "paper")):
        r.gw.poll()
        doc = r.gw.snapshot_doc()
        assert doc["schema"] == "quantdesk/snapshot@2" and doc["env"] == want
        contracts.validate("snapshot", doc)


def test_d032_pages_carry_the_env_word_through_cores_scrubber() -> None:
    for env in Environment:
        text = runtime.page_text(env, "execution: kill_engaged")
        assert sanitise.scrub(text).startswith(f"{env.value}: ")  # the word survives core's page scrubber


# ---- design 6.5: nothing outside the wiring names an environment, and nothing compares one -----------------------
WIRING = {"runtime.py", "__main__.py", "broker/alpaca.py", "broker/stream.py", "gateway.py", "risk/guard.py"}
NO_IMPORT = ("oms/", "protect/", "reconcile/", "risk/sizing.py", "risk/limits.py", "risk/margin.py")


def _sources() -> list[tuple[str, ast.Module]]:
    return [(str(f.relative_to(SRC)), ast.parse(f.read_text())) for f in sorted(SRC.rglob("*.py"))]


def test_d032_env_isolation() -> None:
    named, compared, imported = set(), [], []
    for rel, tree in _sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == "Environment":
                named.add(rel)
            if (
                isinstance(node, ast.ImportFrom)
                and any(a.name == "Environment" for a in node.names)
                and rel.startswith(NO_IMPORT)
            ):
                imported.append(rel)
            if isinstance(node, ast.Compare):
                parts = [node.left, *node.comparators]
                for p in parts:
                    if isinstance(p, ast.Attribute) and isinstance(p.value, ast.Name) and p.value.id == "Environment":
                        compared.append(f"{rel}:{node.lineno}")
                    if isinstance(p, ast.Constant) and p.value in ("paper", "live"):
                        compared.append(f"{rel}:{node.lineno}")
                    if isinstance(p, ast.Attribute) and p.attr == "env":
                        compared.append(f"{rel}:{node.lineno}")
    assert named <= WIRING, named - WIRING
    assert compared == [] and imported == []


# ---- the adapter is checked against the owner's policy, in the policy's env ------------------------------------------
@pytest.mark.parametrize(
    ("env", "number", "codes"),
    [
        ("paper", PAPER_NUMBER, []),
        ("paper", LAB, ["ACCOUNT_DENYLISTED", "ACCOUNT_MISMATCH"]),
        ("paper", "PA0000000043", ["ACCOUNT_MISMATCH"]),
        ("paper", ACCOUNT, ["ACCOUNT_NOT_PAPER", "ACCOUNT_MISMATCH"]),
        ("live", ACCOUNT, []),
        ("live", PAPER_NUMBER, ["ACCOUNT_IS_PAPER", "ACCOUNT_MISMATCH"]),
    ],
)
def test_d032_startup_account_check_is_the_policys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: str, number: str, codes: list[str]
) -> None:
    _, broker, _ = _build(tmp_path, monkeypatch, env, PAPER_NUMBER if env == "paper" else ACCOUNT)
    assert broker._account_check(number) == codes


def test_m1_a_string_env_is_refused_and_the_paper_env_builds_its_own_host() -> None:
    with pytest.raises(ConfigError):
        AlpacaBroker(SecretStr("k"), SecretStr("k"), "paper", account_check=lambda _n: [])  # type: ignore[arg-type]
    b = AlpacaBroker(SecretStr("k"), SecretStr("k"), Environment.PAPER, account_check=lambda _n: [])
    assert b.base == base_url_for(Environment.PAPER, Host.TRADING) != base_url_for(Environment.LIVE, Host.TRADING)


@pytest.mark.parametrize(("field", "value"), [("multiplier", "4"), ("options_approved_level", 3)])
def test_d032_f5_not_relaxed_on_paper(tmp_path: Path, field: str, value: object) -> None:
    r = _paper_rig(tmp_path)
    setattr(r.b, field, value)
    r.arm(env="paper")
    assert not r.gw.armed() and "ACCOUNT_FACTS_MISMATCH" in r.gw.arm_refused
