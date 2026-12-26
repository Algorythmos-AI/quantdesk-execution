"""Automatic arming as the service is really put together: `runtime.build` gives the gateway its chain, and `serve`
writes the flat view after each poll."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from quantdesk_core.kill import KillFiles, KillState

from quantdesk_execution import __main__ as cli
from quantdesk_execution import disarm_report, runtime
from quantdesk_execution.api_client import ApiClient
from quantdesk_execution.auto_arm import flat_view, marker, night, take
from quantdesk_execution.auto_arm.chain import send_thread
from quantdesk_execution.config import Settings
from quantdesk_execution.lease.locks import process_lock
from unit.test_d032_account_gate import _serve
from unit.test_d032_env import PAPER_NUMBER, _build


def _client(method: Any) -> ApiClient:
    c = method.__self__
    assert isinstance(c, ApiClient)
    return c


def test_wiring_build_gives_the_serving_gateway_its_chain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gw, _b, _ = _build(tmp_path, monkeypatch, "paper", PAPER_NUMBER, {"QD_AUTO_ARM_DECISIONS": str(tmp_path / "dec")})
    c = gw.auto
    assert c.wired and c.serving and gw.disarm_told.polls
    assert c.data_dir == gw.data_dir and c.decisions_dir == tmp_path / "dec" and c.account_ref == "desk-main"
    assert c.trades_dir == gw.oms.store.root and c.engines == tuple(gw.engines)
    assert c.latches is gw.latches  # the same latches the gateway trips
    # the state comes with the poll's own read of the arming: no read of the chain's own
    assert c._auto_state.__name__ == "last_auto" and c._at_hand == c._auto_state


def test_wiring_each_report_has_a_client_of_its_own_with_the_gateways_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each is sent from a thread of its own: it shares no connection and no last-used signing time with the polls."""
    gw, _b, _ = _build(tmp_path, monkeypatch, "paper", PAPER_NUMBER)
    assert gw.auto.switch is not None
    marker_s, take_s = _client(gw.auto.switch.send), _client(gw.auto._report_take)
    polls = _client(gw.auto._auto_state)
    disarm_s = _client(gw.report_disarm)
    assert len({id(c) for c in (marker_s, take_s, disarm_s, polls)}) == 4
    assert marker_s.key_id == take_s.key_id == disarm_s.key_id == polls.key_id == "gateway-1"
    assert gw.report_disarm.__name__ == "report_disarm" and gw.disarm_told.spawn is disarm_report.send_thread
    assert gw.auto.spawn is send_thread and gw.auto._report_take.__name__ == "report_take"
    assert gw.auto.switch.send.__name__ == "report_suspended" and gw.auto.switch.account_ref == "desk-main"


def _night_in_force(tmp_path: Path) -> None:
    night.write(tmp_path, night.Night(night.TAKEN, "2026-12-01", "2026-12-01T09:48:00-05:00"), runtime.utcnow())


def test_wiring_a_serve_that_starts_under_an_automatic_arming_suspends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real chain of a real `build`, in the real `serve`: suspended under the lock, before anything else runs."""
    _night_in_force(tmp_path)
    gw, _b, _ = _build(tmp_path, monkeypatch, "paper", PAPER_NUMBER)
    assert not marker.read(tmp_path).present and night.read(tmp_path).in_force  # building alone judges nothing
    ran: list[str] = []
    real = gw.auto.started

    def started() -> None:
        with process_lock(tmp_path / "gateway.lock") as free:
            ran.append(f"started, lock {'free' if free else 'held'}")
        real()

    monkeypatch.setattr(gw.auto, "started", started)

    def verify_account() -> bool:
        ran.append("account")
        return True

    broker = SimpleNamespace(verify_account=verify_account, account_refused=())
    _serve(monkeypatch, tmp_path, broker, lambda: ran.append(f"poll {marker.read(tmp_path).code}"), ran, gw.auto)
    assert cli.main(["serve"]) == cli.OK
    assert ran[:3] == ["started, lock held", "account", "stream"]
    assert [x for x in ran if x.startswith("poll")] == ["poll AUTO_RESTART"] * 3
    assert not night.read(tmp_path).in_force


@pytest.mark.parametrize("suspended", [False, True])
def test_wiring_a_second_start_beside_a_running_one_touches_neither_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, suspended: bool
) -> None:
    """The running gateway holds the night in force. A second `serve` is refused by the lock, and leaves the
    suspended marker and the night's file byte for byte as they were."""
    _build(tmp_path, monkeypatch, "paper", PAPER_NUMBER)  # the patches, and the running one's files
    _night_in_force(tmp_path)
    if suspended:
        marker.write(tmp_path, "LATCH_DAY", runtime.utcnow())

    def files() -> list[tuple[str, bytes, int]]:
        return [(p.name, p.read_bytes(), p.stat().st_mtime_ns) for p in sorted(tmp_path.glob("auto-arm*"))]

    before = files()
    assert len(before) == 2 + 2 * suspended  # the night and the lock; the marker and its memory
    for k, v in {"QD_DATA": str(tmp_path), "QD_CONTROL": str(tmp_path), "QD_ACCOUNT_REF": "desk-main"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("QD_LIVE", "false")
    logs: list[Any] = []
    monkeypatch.setattr(runtime, "log", lambda event, **kw: logs.append((event, kw)))
    lock = Settings.from_environ({"QD_DATA": str(tmp_path), "QD_ACCOUNT_REF": "desk-main"}).paths.lock
    with process_lock(lock) as running:
        assert running
        assert cli.main(["serve"]) == cli.REFUSED
    assert ("refused_to_start", {"codes": ["GATEWAY_ALREADY_RUNNING"]}) in logs
    assert files() == before


def test_wiring_a_job_beside_the_gateway_suspends_nothing_and_tells_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _build(tmp_path, monkeypatch, "paper", PAPER_NUMBER)
    _night_in_force(tmp_path)
    env = {"QD_DATA": str(tmp_path), "QD_CONTROL": str(tmp_path), "QD_ACCOUNT_REF": "desk-main"}
    gw = runtime.build(Settings.from_environ(env), {"QD_LIVE": "false"}, job=True)[0]
    assert not gw.auto.serving and gw.auto.step(None) is None and not gw.disarm_told.polls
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


@pytest.mark.parametrize("scope", ["root", "engine"])
@pytest.mark.parametrize("level", list(KillState))
def test_wiring_the_built_chain_watches_the_kill_folder_and_no_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, level: KillState, scope: str
) -> None:
    """The kill folder is not the data folder on the host: `/control`, which the api writes. A kill of every level there
    suspends; a change in the data folder is none."""
    control = tmp_path / "control"
    control.mkdir()
    gw, _b, _ = _build(tmp_path, monkeypatch, "paper", PAPER_NUMBER, {"QD_CONTROL": str(control)})
    c = gw.auto
    c.started()
    for i in range(3):
        (tmp_path / f"some-file-{i}").write_text("x")
        os.utime(tmp_path, (1e9 + i, 1e9 + i))
        assert c.step(None) is None and not marker.read(tmp_path).present
    engine = gw.engines[0]
    KillFiles(control, engine, engines=gw.engines).set(level, scope, "owner", "TEST", runtime.utcnow())
    c.step(None)
    m = marker.read(tmp_path)
    assert m.present and m.code == "KILL" and take.kill_view(control, gw.engines).in_force
