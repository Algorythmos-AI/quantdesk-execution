"""Automatic arming as the service is really put together: `runtime.build` gives the gateway its chain, and `serve`
writes the flat view after each poll."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from quantdesk_execution import __main__ as cli
from quantdesk_execution import runtime
from quantdesk_execution.api_client import ApiClient
from quantdesk_execution.auto_arm import flat_view, marker, night
from quantdesk_execution.config import Settings
from unit.test_d032_account_gate import _serve
from unit.test_d032_env import PAPER_NUMBER, _build


def _client(method: Any) -> ApiClient:
    c = method.__self__
    assert isinstance(c, ApiClient)
    return c


def test_wiring_build_gives_the_serving_gateway_its_chain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gw, _b, _ = _build(tmp_path, monkeypatch, "paper", PAPER_NUMBER, {"QD_AUTO_ARM_DECISIONS": str(tmp_path / "dec")})
    c = gw.auto
    assert c.wired and c.serving
    assert c.data_dir == gw.data_dir and c.decisions_dir == tmp_path / "dec" and c.account_ref == "desk-main"
    assert c.trades_dir == gw.oms.store.root and c.engines == tuple(gw.engines)
    assert c.latches is gw.latches  # the same latches the gateway trips


def test_wiring_the_markers_report_has_a_client_of_its_own_with_the_gateways_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is sent from a thread of its own: it shares no connection and no last-used signing time with the polls."""
    gw, _b, _ = _build(tmp_path, monkeypatch, "paper", PAPER_NUMBER)
    assert gw.auto.switch is not None
    mine, polls = _client(gw.auto.switch.send), _client(gw.auto._report_take)
    assert mine is not polls and mine.key_id == polls.key_id == "gateway-1"
    assert gw.auto.switch.send.__name__ == "report_suspended" and gw.auto.switch.account_ref == "desk-main"


def _night_in_force(tmp_path: Path) -> None:
    night.write(tmp_path, night.Night(night.TAKEN, "2026-12-01", "2026-12-01T09:48:00-05:00"), runtime.utcnow())


def test_wiring_a_serve_that_starts_under_an_automatic_arming_suspends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _night_in_force(tmp_path)
    _build(tmp_path, monkeypatch, "paper", PAPER_NUMBER)
    assert marker.read(tmp_path).code == "AUTO_RESTART"


def test_wiring_a_job_beside_the_gateway_suspends_nothing_and_tells_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(tmp_path, monkeypatch, "paper", PAPER_NUMBER)
    _night_in_force(tmp_path)
    env = {"QD_DATA": str(tmp_path), "QD_CONTROL": str(tmp_path), "QD_ACCOUNT_REF": "desk-main"}
    gw = runtime.build(Settings.from_environ(env), {"QD_LIVE": "false"}, job=True)[0]
    assert not gw.auto.serving and gw.auto.step(None) is None
    assert not marker.read(tmp_path).present and night.read(tmp_path).in_force


# ---- serve writes the flat view ---------------------------------------------------------------------------------------
def test_wiring_serve_writes_the_flat_view_after_each_poll(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    made: list[Any] = []

    class Writer:
        def __init__(self, gw: Any, data_dir: Path, log: Any) -> None:
            made.append((gw, data_dir, log))

        def write(self) -> None:
            ran.append("flat")

    monkeypatch.setattr(flat_view, "Writer", Writer)
    broker = SimpleNamespace(verify_account=lambda: True, account_refused=())
    _serve(monkeypatch, tmp_path, broker, lambda: ran.append("poll"), ran)
    assert cli.main(["serve"]) == cli.OK
    assert ran == ["stream", "http", *["poll", "health", "flat"] * 3]
    assert len(made) == 1 and made[0][1] == tmp_path and made[0][2] is runtime.log


def test_wiring_a_poll_that_raises_writes_no_flat_view(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []
    monkeypatch.setattr(flat_view.Writer, "write", lambda _w: ran.append("flat"))
    broker = SimpleNamespace(verify_account=lambda: True, account_refused=())

    def poll() -> None:
        ran.append("poll")
        if ran.count("poll") == 2:
            raise RuntimeError("half-way")

    _serve(monkeypatch, tmp_path, broker, poll, ran)
    assert cli.main(["serve"]) == cli.OK
    assert ran == ["stream", "http", "poll", "health", "flat", "poll", "poll", "health", "flat"]


def test_wiring_no_job_writes_the_flat_view() -> None:
    """One writer: the serving process. A job's own view of the broker is not the gateway's."""
    src = Path(runtime.__file__).parent
    users = [p.name for p in src.rglob("*.py") if "flat_view.Writer(" in p.read_text(encoding="utf-8")]
    assert users == ["__main__.py"]
