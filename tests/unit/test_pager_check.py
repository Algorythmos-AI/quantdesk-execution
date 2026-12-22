"""A9 (plan-safety 2026-12-18): the 09:05 pager check and the arming rule it feeds.

- `jobs.pager_check` probes each paging channel once, quietly (core's `Alerts.probe`), and writes its verdict to
  `<data>/pager-check.json` atomically. It shares the gateway's alerts root and must not disturb it.
- Arming and the 09:20 arm-window check refuse PAGER_UNVERIFIED unless that file holds today's check (New York) with
  BOTH Pushover and Telegram accepted (decision 3). Nothing else passes.
- PAGER_UNVERIFIED refuses arming only: it never turns entries off, never fails the fit ping, never blocks an exit.
- A held PAGE_LOST also ends on a passing pager check taken strictly after the loss.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core import pushover
from quantdesk_core.alerts import Alerts, PageLostError, Pager
from quantdesk_core.clock import ET
from quantdesk_core.config import ConfigError, Environment
from quantdesk_core.pushover import PushoverTarget
from quantdesk_core.telegram import TelegramTarget

from doubles.rig import Rig
from quantdesk_execution import __main__ as cli
from quantdesk_execution import jobs, runtime
from quantdesk_execution.gateway import (
    PAGE_LOST_FILE,
    PAGER_CHANNELS,
    PAGER_CHECK_FILE,
    PAGER_CHECK_SCHEMA,
    pager_check_passed,
)
from quantdesk_execution.risk.latches import durable_remove

TG = TelegramTarget.of(SecretStr("4242:test-token-for-tests-only_x"), "-1007")  # test values, real shapes only
PO = PushoverTarget(SecretStr("t" * 30), SecretStr("u" * 30))


class Wire:
    """Each channel's wire, recorded; the answers can be changed per test."""

    def __init__(self) -> None:
        self.tg: list[httpx.Request] = []
        self.po: list[httpx.Request] = []
        self.tg_answer: Callable[[httpx.Request], httpx.Response] = lambda r: httpx.Response(200, json={"ok": True})
        self.po_answer: Callable[[httpx.Request], httpx.Response] = lambda r: httpx.Response(
            200, json={"status": 1, "request": "r"}
        )

    def _tg(self, req: httpx.Request) -> httpx.Response:
        self.tg.append(req)
        return self.tg_answer(req)

    def _po(self, req: httpx.Request) -> httpx.Response:
        self.po.append(req)
        return self.po_answer(req)

    def alerts(self, root: Path, pushover_target: PushoverTarget | None = PO) -> Alerts:
        return Alerts(
            root,
            TG,
            transport=httpx.MockTransport(self._tg),
            pushover_target=pushover_target,
            pushover_transport=httpx.MockTransport(self._po),
        )


def _doc(r: Rig) -> dict[str, Any]:
    return dict(json.loads((r.data / PAGER_CHECK_FILE).read_text(encoding="utf-8")))


def _write(r: Rig, doc: Any) -> None:
    (r.data / PAGER_CHECK_FILE).write_text(doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")


def _good(r: Rig, at: dt.datetime | None = None) -> dict[str, Any]:
    t = (at or r.clock()).astimezone(dt.UTC)
    return {
        "schema": PAGER_CHECK_SCHEMA,
        "ny_date": t.astimezone(ET).date().isoformat(),
        "ts": t.isoformat(),
        "channels": {"pushover": "accepted", "telegram": "accepted"},
    }


def _refused_arming(r: Rig) -> list[str]:
    """Arm (the rig writes no check: `pager_verified` is off) and return the refusal codes."""
    r.arm()
    assert r.gw.arming is None and not r.gw.armed()
    return list(r.gw.arm_refused)


def _unverified_rig(tmp_path: Path) -> Rig:
    r = Rig(tmp_path)
    r.pager_verified = False
    (r.data / PAGER_CHECK_FILE).unlink()
    return r


# ---- the arming rule (decision 3) ------------------------------------------------------------------------------


def _yesterday(r: Rig) -> Any:
    return _good(r, r.clock() - dt.timedelta(days=1))


def _tomorrow(r: Rig) -> Any:
    return _good(r, r.clock() + dt.timedelta(days=1))


def _channels(**ch: str) -> Callable[[Rig], Any]:
    def make(r: Rig) -> Any:
        d = _good(r)
        d["channels"] = ch
        return d

    return make


def _field(**over: Any) -> Callable[[Rig], Any]:
    def make(r: Rig) -> Any:
        return _good(r) | over

    return make


def _ts_on_another_day(r: Rig) -> Any:
    d = _good(r)
    d["ts"] = (r.clock() - dt.timedelta(days=1)).astimezone(dt.UTC).isoformat()  # dated today, taken yesterday
    return d


def _naive(r: Rig) -> Any:
    d = _good(r)
    d["ts"] = r.clock().astimezone(dt.UTC).replace(tzinfo=None).isoformat()
    return d


def _ahead(r: Rig) -> Any:
    return _good(r, r.clock() + dt.timedelta(minutes=5))


CASES: dict[str, Callable[[Rig], Any] | None] = {
    "missing": None,
    "unreadable": lambda r: b"\xff\xfe\x00 not text",
    "malformed_json": lambda r: '{"ny_date": "2026-12-01", ',
    "not_an_object": lambda r: '["accepted", "accepted"]',
    "too_deep_to_parse": lambda r: "[" * 100_000,
    "wrong_schema": _field(schema="quantdesk-execution/pager-check@0"),
    "no_ny_date": _field(ny_date=None),
    "bad_ny_date": _field(ny_date="2026-13-45"),
    "yesterday": _yesterday,
    "tomorrow": _tomorrow,
    "dated_tomorrow_stamped_now": lambda r: _good(r) | {"ny_date": (r.gw.ny_date() + dt.timedelta(days=1)).isoformat()},
    "ts_on_another_day": _ts_on_another_day,
    "ts_without_offset": _naive,
    "ts_ahead_of_the_clock": _ahead,
    "channels_not_a_mapping": _field(channels=["accepted", "accepted"]),
    "pushover_only": _channels(pushover="accepted"),
    "telegram_only": _channels(telegram="accepted"),
    "a_third_channel": _channels(pushover="accepted", telegram="accepted", relay="accepted"),
    "pushover_not_configured": _channels(pushover="not_configured", telegram="accepted"),
    "telegram_not_configured": _channels(pushover="accepted", telegram="not_configured"),
    "pushover_refused": _channels(pushover="refused", telegram="accepted"),
    "telegram_refused": _channels(pushover="accepted", telegram="refused"),
    "pushover_unreachable": _channels(pushover="unreachable", telegram="accepted"),
    "telegram_unreachable": _channels(pushover="accepted", telegram="unreachable"),
    "accepted_spelled_otherwise": _channels(pushover="Accepted", telegram="accepted"),
    "accepted_as_true": _channels(pushover=True, telegram=True),  # type: ignore[arg-type]
}


@pytest.mark.parametrize("case", list(CASES))
def test_pager_check_missing_stale_or_failed_refuses_PAGER_UNVERIFIED(tmp_path: Path, case: str) -> None:  # noqa: N802
    r = _unverified_rig(tmp_path)
    make = CASES[case]
    if make is not None:
        doc = make(r)
        if isinstance(doc, bytes):
            (r.data / PAGER_CHECK_FILE).write_bytes(doc)
        else:
            _write(r, doc)
    assert "PAGER_UNVERIFIED" in _refused_arming(r)  # the arming
    assert "PAGER_UNVERIFIED" in r.gw.common_arm_codes(r.b.account(), calendar_covered=True)  # and 09:20's list


def test_pager_check_both_channels_accepted_today_arms(tmp_path: Path) -> None:
    r = _unverified_rig(tmp_path)
    _write(r, _good(r))
    r.arm()
    assert r.gw.armed() and "PAGER_UNVERIFIED" not in r.gw.common_arm_codes(r.b.account(), calendar_covered=True)


def test_pager_check_taken_after_midnight_new_york_is_today_s_whatever_the_utc_date(tmp_path: Path) -> None:
    r = _unverified_rig(tmp_path)
    ny = r.clock().astimezone(ET)
    morning = ny.replace(hour=0, minute=1)  # 05:01 UTC: same UTC day; and 20:00 NY the day before is the next UTC day
    _write(r, _good(r, morning))
    assert pager_check_passed(r.data, ny.date(), r.clock()) is not None
    evening = (ny - dt.timedelta(days=1)).replace(hour=20)
    assert evening.astimezone(dt.UTC).date() == ny.date()  # UTC says today
    _write(r, _good(r, evening))
    assert pager_check_passed(r.data, ny.date(), r.clock()) is None  # New York says yesterday


def test_pager_check_without_pushover_means_arming_is_never_possible(tmp_path: Path) -> None:
    """An absent Pushover (the "absent" marker, decision 6) is `not_configured` every morning: no day can arm."""
    r = _unverified_rig(tmp_path)
    for _ in range(3):
        _write(r, _channels(pushover="not_configured", telegram="accepted")(r))
        assert "PAGER_UNVERIFIED" in _refused_arming(r)
        r.clock.t += dt.timedelta(days=1)
        r.arm_record = None
        r.gw.poll()
    r.restart()
    _write(r, _channels(pushover="not_configured", telegram="accepted")(r))
    assert "PAGER_UNVERIFIED" in _refused_arming(r)


def test_a_malformed_or_half_present_pushover_pair_keeps_telegram_and_refuses_arming(tmp_path: Path) -> None:
    """R1: a gateway whose own pager was built without Pushover refuses arming even on a passing check file (taken
    by a job container whose secrets were good), and keeps paging and managing on Telegram."""
    r = Rig(tmp_path)
    r.pager_channels = ("telegram",)
    r.restart()
    r.verify_pager()
    assert "PAGER_UNVERIFIED" in _refused_arming(r)
    assert "PAGE_LOST" not in r.gw.entries_off and "PAGER_UNAVAILABLE" not in r.gw.entries_off  # Telegram still pages
    r.pager_channels = PAGER_CHANNELS
    r.restart()
    r.arm()
    assert r.gw.armed()


def test_the_gateway_is_told_which_channels_its_own_pager_has(tmp_path: Path) -> None:
    w = Wire()
    both = Pager(w.alerts(tmp_path / "a"))
    tg_only = Pager(w.alerts(tmp_path / "b", None))
    try:
        assert runtime.pager_channels(both) == ("pushover", "telegram")
        assert runtime.pager_channels(tg_only) == ("telegram",)
        assert runtime.pager_channels(None) == ()
    finally:
        both.close(1.0)
        tg_only.close(1.0)


def test_a_refused_arming_passes_once_the_09_05_check_passes(tmp_path: Path) -> None:
    """The owner's record, refused before 09:05, is checked again every poll: the passing check arms it."""
    r = _unverified_rig(tmp_path)
    assert "PAGER_UNVERIFIED" in _refused_arming(r)
    _write(r, _good(r))
    r.gw.poll()
    assert r.gw.armed()


def test_a_later_failed_check_overrides_an_earlier_pass_the_same_day(tmp_path: Path) -> None:
    r = _unverified_rig(tmp_path)
    w = Wire()
    assert jobs.pager_check(r.data, lambda: w.alerts(r.data / "alerts"), now=r.clock) == jobs.OK
    assert pager_check_passed(r.data, r.gw.ny_date(), r.clock()) is not None

    def bad() -> Alerts:
        raise ConfigError("TELEGRAM_SECRET_BAD", "qd_telegram_bot_token")

    r.clock.t += dt.timedelta(minutes=30)
    assert jobs.pager_check(r.data, bad, now=r.clock) == jobs.REFUSED
    assert _doc(r)["channels"] == {"pushover": "not_configured", "telegram": "not_configured"}
    assert "PAGER_UNVERIFIED" in _refused_arming(r)


def test_pager_unverified_is_in_the_one_refusal_list_for_09_20_and_arming(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    serve = r.gw
    rec = serve.arming
    assert rec is not None
    jobs.write_health(serve, r.data / "health.json", "1.0.0")
    r.build(job=True)
    job = r.gw
    assert serve.pre_arm_codes(rec, r.b.account()) == [] and jobs.readiness_codes(job) == []
    (r.data / PAGER_CHECK_FILE).unlink()
    assert "PAGER_UNVERIFIED" in serve.pre_arm_codes(rec, r.b.account())
    assert "PAGER_UNVERIFIED" in jobs.readiness_codes(job)
    assert jobs.arm_window_check(job) == jobs.REFUSED and "ARM_WINDOW_NOT_READY" in r.pages


# ---- PAGER_UNVERIFIED is an arming refusal only ------------------------------------------------------------------


def test_pager_unverified_never_turns_entries_off_or_blocks_an_exit(tmp_path: Path) -> None:
    """An armed session whose check file goes bad keeps its entries (arming is judged once); and a restart with no
    check (the arming is not restored) still manages and exits the open trade."""
    r = Rig(tmp_path)
    r.arm()
    doc, t = r.entered()
    (r.data / PAGER_CHECK_FILE).unlink()
    r.gw.poll()
    assert r.gw.armed() and "PAGER_UNVERIFIED" not in r.gw.entries_off
    assert "PAGER_UNVERIFIED" not in r.gw.engine_state("gap_hunter")["entries_off_codes"]
    r.pager_verified = False
    r.restart()
    r.beat()
    r.gw.poll()
    r.gw.poll()
    assert not r.gw.armed() and "PAGER_UNVERIFIED" in r.gw.arm_refused  # not restored
    assert t.stop_broker_id is not None and r.b.orders[t.stop_broker_id].status in ("new", "accepted")
    r.fill_sells_when_sleeping("ABC")
    out = r.submit(r.intent("exit", qty=10, limit=19.9, stop=None))
    assert out.status == "accepted", out.codes
    assert r.oms.trades[doc["intent_id"]].state == "closed"


def test_pager_unverified_is_not_a_fit_word(tmp_path: Path) -> None:
    """Every night before 09:05 has no check for the new day: a held position must not fail the dead-man ping."""
    r = Rig(tmp_path)
    r.gw.pager_check = lambda: None
    r.gw.stream_healthy = True
    r.arm()
    r.entered()
    (r.data / PAGER_CHECK_FILE).unlink()
    r.gw.poll()
    assert r.gw.fitness() == (True, None, False)
    assert r.gw.common_arm_codes(r.b.account(), calendar_covered=True) == ["PAGER_UNVERIFIED"]


# ---- the job ---------------------------------------------------------------------------------------------------


def _shared_root(root: Path) -> dict[str, bytes]:
    """The gateway's state under the alerts root: a spooled page per channel, an overdue 60 s marker of a
    priority-5 page, and a latch. Returned as {relative path: bytes}."""
    (root / "spool" / "telegram").mkdir(parents=True)
    (root / "spool" / "pushover").mkdir(parents=True)
    (root / "spool" / ".p5").mkdir(parents=True)
    page = {"id": "p1", "at": "2026-12-01T15:00:00+00:00", "priority": 5, "key": "k", "title": "t", "message": "m"}
    (root / "spool" / "telegram" / "00000000000000000001-p1.json").write_text(json.dumps(page))
    (root / "spool" / "pushover" / "00000000000000000001-p1.json").write_text(json.dumps(page))
    (root / "spool" / ".p5" / "p1.json").write_text(json.dumps({"raised": 0.0}))  # long overdue: a loss to claim
    (root / "state.json").write_text(json.dumps({"telegram|k@1": {"firing": True, "via": "sent"}}))
    return _snapshot(root)


def _snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file() and p.name != ".last"}


def test_pager_check_writes_one_verdict_per_channel_and_spools_nothing(tmp_path: Path) -> None:
    root = tmp_path / "alerts"
    before = _shared_root(root)
    threads = {t.name for t in threading.enumerate()}
    w = Wire()
    lines: list[tuple[str, dict[str, Any]]] = []
    now = dt.datetime(2026, 12, 1, 14, 5, tzinfo=dt.UTC)  # 09:05 New York
    code = jobs.pager_check(tmp_path, lambda: w.alerts(root), now=lambda: now, log=lambda e, **f: lines.append((e, f)))
    assert code == jobs.OK
    doc = json.loads((tmp_path / PAGER_CHECK_FILE).read_text(encoding="utf-8"))
    assert doc == {
        "schema": PAGER_CHECK_SCHEMA,
        "ny_date": "2026-12-01",
        "ts": "2026-12-01T14:05:00+00:00",
        "channels": {"pushover": "accepted", "telegram": "accepted"},
    }
    # quiet tests only, one per channel (decision 4): Telegram silent; Pushover validate, then priority -1
    assert len(w.tg) == 1 and json.loads(w.tg[0].content)["disable_notification"] is True
    assert [r.url.path for r in w.po] == [pushover.VALIDATE_PATH, pushover.MESSAGES_PATH]
    assert parse_qs(w.po[1].content.decode())["priority"] == ["-1"]
    # the gateway's spool, latches and 60 s marker are exactly as they were: nothing flushed, claimed or written
    assert _snapshot(root) == before
    assert {t.name for t in threading.enumerate()} - threads == set()  # no Pager threads
    assert lines == [
        ("pager_check", {"ny_date": "2026-12-01", "passed": True, "pushover": "accepted", "telegram": "accepted"})
    ]
    assert not list(tmp_path.glob(".*.tmp"))  # written by rename: no temp file left


@pytest.mark.parametrize(
    ("po", "tg", "want"),
    [
        (lambda r: httpx.Response(401), None, {"pushover": "refused", "telegram": "accepted"}),
        (lambda r: httpx.Response(500), None, {"pushover": "unreachable", "telegram": "accepted"}),
        (None, lambda r: httpx.Response(403, json={"ok": False}), {"pushover": "accepted", "telegram": "refused"}),
    ],
)
def test_pager_check_a_channel_that_did_not_accept_exits_3(
    tmp_path: Path, po: Any, tg: Any, want: dict[str, str]
) -> None:
    w = Wire()
    if po is not None:
        w.po_answer = po
    if tg is not None:
        w.tg_answer = tg
    now = dt.datetime(2026, 12, 1, 14, 5, tzinfo=dt.UTC)
    assert jobs.pager_check(tmp_path, lambda: w.alerts(tmp_path / "alerts"), now=lambda: now) == jobs.REFUSED
    assert json.loads((tmp_path / PAGER_CHECK_FILE).read_text(encoding="utf-8"))["channels"] == want


def test_pager_check_without_pushover_writes_not_configured(tmp_path: Path) -> None:
    w = Wire()
    now = dt.datetime(2026, 12, 1, 14, 5, tzinfo=dt.UTC)
    assert jobs.pager_check(tmp_path, lambda: w.alerts(tmp_path / "a", None), now=lambda: now) == jobs.REFUSED
    doc = json.loads((tmp_path / PAGER_CHECK_FILE).read_text(encoding="utf-8"))
    assert doc["channels"] == {"pushover": "not_configured", "telegram": "accepted"} and not w.po


def test_pager_check_a_probe_that_raises_or_answers_nonsense_is_unreachable(tmp_path: Path) -> None:
    class Raises:
        def probe(self) -> dict[str, str]:
            raise RuntimeError("boom")

    class Nonsense:
        def probe(self) -> dict[str, str]:
            return {"pushover": "sent", "telegram": "accepted", "relay": "accepted"}

    now = dt.datetime(2026, 12, 1, 14, 5, tzinfo=dt.UTC)
    assert jobs.pager_check(tmp_path, Raises, now=lambda: now) == jobs.REFUSED
    doc = json.loads((tmp_path / PAGER_CHECK_FILE).read_text(encoding="utf-8"))
    assert doc["channels"] == {"pushover": "unreachable", "telegram": "unreachable"}
    assert jobs.pager_check(tmp_path, Nonsense, now=lambda: now) == jobs.REFUSED
    doc = json.loads((tmp_path / PAGER_CHECK_FILE).read_text(encoding="utf-8"))
    assert doc["channels"] == {"pushover": "unreachable", "telegram": "accepted"}


def test_pager_check_that_cannot_write_its_verdict_fails_and_leaves_no_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = Wire()
    now = dt.datetime(2026, 12, 1, 14, 5, tzinfo=dt.UTC)
    assert jobs.pager_check(tmp_path, lambda: w.alerts(tmp_path / "alerts"), now=lambda: now) == jobs.OK

    def no_disk(path: Path, text: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(jobs, "durable_write", no_disk)
    w.po_answer = lambda r: httpx.Response(401)
    assert jobs.pager_check(tmp_path, lambda: w.alerts(tmp_path / "alerts"), now=lambda: now) == jobs.FAILED
    assert not (tmp_path / PAGER_CHECK_FILE).exists()  # the morning's pass does not stand for a failed run


def test_a_pager_check_killed_while_probing_leaves_no_earlier_pass(tmp_path: Path) -> None:
    """The morning's pass is removed before the probe: a run killed at its 120 s timeout (or one that dies in any
    other way before it writes) leaves no file, so arming refuses PAGER_UNVERIFIED rather than trusting a pass the
    killed run may have disproved."""
    r = _unverified_rig(tmp_path)
    w = Wire()
    assert jobs.pager_check(r.data, lambda: w.alerts(r.data / "alerts"), now=r.clock) == jobs.OK
    assert pager_check_passed(r.data, r.gw.ny_date(), r.clock()) is not None
    seen: list[bool] = []

    class Killed:
        def probe(self) -> dict[str, str]:
            seen.append((r.data / PAGER_CHECK_FILE).exists())
            raise SystemExit(143)  # SIGTERM from the unit's timeout

    r.clock.t += dt.timedelta(minutes=30)
    with pytest.raises(SystemExit):
        jobs.pager_check(r.data, Killed, now=r.clock)
    assert seen == [False]  # gone before the probe started
    assert not (r.data / PAGER_CHECK_FILE).exists()
    assert "PAGER_UNVERIFIED" in _refused_arming(r)


def test_a_pager_check_that_cannot_remove_the_old_verdict_exits_1_without_probing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the earlier verdict cannot be removed, the run cannot promise to leave no stale pass behind: it probes
    nothing and exits 1 (the unit's own alert pages the owner)."""
    probed: list[int] = []

    class Probe:
        def probe(self) -> dict[str, str]:
            probed.append(1)
            return {"pushover": "accepted", "telegram": "accepted"}

    def no_remove(path: Path) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(jobs, "durable_remove", no_remove)
    lines: list[tuple[str, dict[str, Any]]] = []
    now = dt.datetime(2026, 12, 1, 14, 5, tzinfo=dt.UTC)
    code = jobs.pager_check(tmp_path, Probe, now=lambda: now, log=lambda e, **f: lines.append((e, f)))
    assert code == jobs.FAILED and probed == []
    doc = json.loads((tmp_path / PAGER_CHECK_FILE).read_text(encoding="utf-8"))  # a failing verdict in its place
    assert doc["channels"] == {"pushover": "unreachable", "telegram": "unreachable"}
    assert lines == [("pager_check_unremovable", {"error": "PermissionError"})]


def test_a_pager_check_that_cannot_remove_the_old_pass_overwrites_it_with_a_failing_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The morning's pass cannot be removed, but the folder allows a rename: it is replaced (temp file and rename)
    by a verdict that fails, so arming reads a failure; nothing is probed and the job exits 1."""
    r = _unverified_rig(tmp_path)
    w = Wire()
    assert jobs.pager_check(r.data, lambda: w.alerts(r.data / "alerts"), now=r.clock) == jobs.OK
    assert pager_check_passed(r.data, r.gw.ny_date(), r.clock()) is not None

    def no_remove(path: Path) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(jobs, "durable_remove", no_remove)
    probed: list[int] = []

    class Probe:
        def probe(self) -> dict[str, str]:
            probed.append(1)
            return {"pushover": "accepted", "telegram": "accepted"}

    r.clock.t += dt.timedelta(minutes=30)
    assert jobs.pager_check(r.data, Probe, now=r.clock) == jobs.FAILED and probed == []
    assert pager_check_passed(r.data, r.gw.ny_date(), r.clock()) is None
    assert _doc(r)["channels"] == {"pushover": "unreachable", "telegram": "unreachable"}
    assert "PAGER_UNVERIFIED" in _refused_arming(r)


def test_durable_remove_removes_a_file_and_passes_when_it_is_already_gone(tmp_path: Path) -> None:
    f = tmp_path / "d" / PAGER_CHECK_FILE
    durable_remove(f)  # neither the file nor its folder exists: nothing to remove
    f.parent.mkdir()
    f.write_text("{}", encoding="utf-8")
    durable_remove(f)
    assert not f.exists()
    durable_remove(f)


def test_pager_check_command_builds_no_gateway_and_no_pager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`python -m quantdesk_execution pager-check` runs core's Alerts and its probe only: a Pager on the gateway's
    alerts root would sweep (claim) its 60 s markers and flush its spool from a second process."""
    w = Wire()
    built: list[Path] = []

    def from_secrets(root: Path, *a: Any, **k: Any) -> Alerts:
        built.append(root)
        return w.alerts(root)

    def never(*a: Any, **k: Any) -> Any:
        raise AssertionError("not for the pager check")

    monkeypatch.setattr(Alerts, "from_secrets", staticmethod(from_secrets))
    monkeypatch.setattr(runtime, "build", never)
    monkeypatch.setattr(Pager, "__init__", never)
    monkeypatch.setenv("QD_DATA", str(tmp_path))
    monkeypatch.setenv("QD_ACCOUNT_REF", "live-main")
    assert cli.main(["pager-check"]) == jobs.OK
    assert built == [tmp_path / "alerts"] and (tmp_path / PAGER_CHECK_FILE).exists()


# ---- PAGE_LOST ends on a passing check taken after the loss -------------------------------------------------------


def _lose_once(r: Rig) -> None:
    told = {"n": 0}

    def check() -> None:
        told["n"] += 1
        if told["n"] == 1:
            raise PageLostError()

    r.gw.pager_check = check
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off


def test_a_second_loss_that_could_not_be_written_is_not_ended_by_a_check_between(tmp_path: Path) -> None:
    """Loss 1 is written, a check passes, then loss 2 happens but its write fails: the file still says loss 1. The
    check is later than loss 1 but earlier than loss 2, so it must not end PAGE_LOST (memory's later loss wins)."""
    r = Rig(tmp_path)
    r.arm()
    r.clock.sleep(60)
    _lose_once(r)  # loss 1, written
    r.clock.sleep(60)
    r.verify_pager()  # a check after loss 1
    r.clock.sleep(60)
    p = r.data / PAGE_LOST_FILE
    keep = p.read_text()
    p.unlink()
    p.mkdir()  # loss 2's write fails
    _lose_once(r)
    p.rmdir()
    p.write_text(keep)  # the file is back to loss 1
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off


def test_a_check_stamped_ahead_of_the_gateway_clock_never_ends_a_loss(tmp_path: Path) -> None:
    """A check stamped 4 s after the loss but ahead of the gateway's clock (a wall clock stepped back) passes the
    arming rule's 5 s slack, yet did not follow the loss: it must not end PAGE_LOST until the clock reaches it."""
    r = Rig(tmp_path)
    r.arm()
    r.clock.sleep(60)
    _lose_once(r)
    r.verify_pager(at=r.clock() + dt.timedelta(seconds=4))
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off
    r.clock.sleep(5)  # the clock passes the check's time: now it did follow the loss
    r.gw.poll()
    assert "PAGE_LOST" not in r.gw.entries_off


def test_page_lost_clears_on_a_passing_pager_check_taken_after_the_loss(tmp_path: Path) -> None:
    """Why: the check proves both channels took a request after the page was lost, which is what PAGE_LOST doubts.
    Without this rule a loss at 09:31 kept entries off all day even after a manual check passed."""
    r = Rig(tmp_path)
    r.arm()
    _lose_once(r)
    lost_at = dt.datetime.fromisoformat(json.loads((r.data / PAGE_LOST_FILE).read_text())["lost_at"])
    r.clock.sleep(60)
    r.verify_pager()  # the owner runs the pager check again
    r.gw.poll()
    assert "PAGE_LOST" not in r.gw.entries_off and r.gw.armed()
    assert pager_check_passed(r.data, r.gw.ny_date(), r.clock()) is not None
    assert dt.datetime.fromisoformat(_doc(r)["ts"]) > lost_at
    r.quotes.set("XYZ", "9.99", "10.01")
    assert r.submit(r.intent(symbol="XYZ", limit=10.0, stop=9.5, qty=3)).status == "accepted"
    r.restart()  # the file is kept, and the check still beats it after a restart
    assert "PAGE_LOST" not in r.gw.entries_off


def test_a_pager_check_from_before_the_loss_never_clears_it(tmp_path: Path) -> None:
    """The 09:05 pass (or one taken in the same second as the loss) says nothing about the page lost after it."""
    r = Rig(tmp_path)
    r.arm()  # a passing check now
    r.clock.sleep(60)
    _lose_once(r)
    for _ in range(3):
        r.gw.poll()
        assert "PAGE_LOST" in r.gw.entries_off
    r.verify_pager()  # same instant as the loss: not after it
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off


def test_a_failed_check_after_the_loss_never_clears_it_and_a_later_failure_brings_it_back(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _lose_once(r)
    r.clock.sleep(60)
    r.verify_pager(pushover="refused")
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off
    r.verify_pager()
    r.gw.poll()
    assert "PAGE_LOST" not in r.gw.entries_off
    r.clock.sleep(60)
    r.verify_pager(telegram="unreachable")  # a later run the same day fails: the loss is doubted again
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off


def test_a_check_stamped_ahead_of_the_clock_never_clears_page_lost(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _lose_once(r)
    r.verify_pager(at=r.clock() + dt.timedelta(minutes=10))
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off


@pytest.mark.parametrize("lost_at", [None, "", "yesterday", "2026-12-01T15:30:00"])
def test_a_loss_without_a_readable_time_is_never_cleared_by_a_check(tmp_path: Path, lost_at: str | None) -> None:
    r = Rig(tmp_path)
    r.arm()
    doc: dict[str, Any] = {"code": "PAGE_LOST", "ny_date": r.gw.ny_date().isoformat()}
    if lost_at is not None:
        doc["lost_at"] = lost_at
    (r.data / PAGE_LOST_FILE).write_text(json.dumps(doc))
    r.clock.sleep(60)
    r.verify_pager()
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off


def test_a_loss_held_in_memory_only_is_never_cleared_by_a_check(tmp_path: Path) -> None:
    """A job (read-only journal) never writes page-lost.json; nor does a gateway whose disk refuses it. With no
    durable time of loss, it holds for its day."""
    r = Rig(tmp_path)
    r.arm()
    (r.data / PAGE_LOST_FILE).mkdir()  # the file cannot be written
    _lose_once(r)
    (r.data / PAGE_LOST_FILE).rmdir()
    r.clock.sleep(60)
    r.verify_pager()
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off


def test_a_second_loss_after_a_clearing_check_holds_again(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    r.arm()
    _lose_once(r)
    r.clock.sleep(60)
    r.verify_pager()
    r.gw.poll()
    assert "PAGE_LOST" not in r.gw.entries_off
    r.clock.sleep(60)
    _lose_once(r)  # later than the check
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off


# ---- a scheduled job's own pages (core 0.3.0's Pager on a shared root) --------------------------------------------


def test_a_job_pager_never_claims_the_gateway_s_lost_page_marker(tmp_path: Path) -> None:
    """core 0.3.0's Pager watchdog claims (removes) every overdue priority-5 marker on its root. A job's Pager on the
    gateway's root would take the gateway's loss away from it, and the gateway would never hold PAGE_LOST."""
    gateway_root = runtime.alerts_root(tmp_path, job=False)
    job_root = runtime.alerts_root(tmp_path, job=True)
    assert gateway_root == tmp_path / "alerts" and job_root != gateway_root
    before = _shared_root(gateway_root)
    w = Wire()
    job_pager = Pager(w.alerts(job_root), tick_s=0.01, flush_every_s=0.01)
    try:
        threading.Event().wait(0.2)  # many watchdog sweeps and flushes
    finally:
        job_pager.close(1.0)
    assert _snapshot(gateway_root) == before  # the marker is still there for the gateway's own watchdog
    gw_pager = Pager(w.alerts(gateway_root), tick_s=0.01)
    try:
        with pytest.raises(PageLostError):  # and the gateway's own pager hears of the loss
            for _ in range(200):
                threading.Event().wait(0.01)
                gw_pager.check()
    finally:
        gw_pager.close(1.0)


def _job_rig(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, pages: runtime.Pages, code: int) -> None:
    def build(*a: Any, **k: Any) -> Any:
        return object(), object(), object(), pages

    def job(gw: Any) -> int:
        pages.page("ARM_WINDOW_NOT_READY")
        return code

    monkeypatch.setattr(runtime, "build", build)
    monkeypatch.setattr(jobs, "arm_window_check", job)
    monkeypatch.setenv("QD_DATA", str(tmp_path))
    monkeypatch.setenv("QD_ACCOUNT_REF", "live-main")


def test_a_job_delivers_its_pages_before_it_exits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A Pager's threads are daemons: a job that returns right after `page` exits with the page still queued."""
    w = Wire()

    def slow(r: httpx.Request) -> httpx.Response:
        threading.Event().wait(0.3)  # a real send takes time: the job returns long before it is done
        return httpx.Response(200, json={"ok": True})

    w.tg_answer = slow
    pages = runtime.Pages(
        Pager(w.alerts(tmp_path / "alerts-jobs")), lambda c: c.lower(), lambda e, **f: None, Environment.LIVE
    )
    _job_rig(monkeypatch, tmp_path, pages, jobs.REFUSED)
    assert cli.main(["arm-window-check"]) == jobs.REFUSED
    assert [json.loads(r.content)["text"] for r in w.tg] and all(
        "arm_window_not_ready" in json.loads(r.content)["text"] for r in w.tg
    )
    assert len(w.po) == 1  # priority 5 goes to Pushover too


def test_a_job_whose_priority_5_page_is_lost_exits_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The job's own work went well, but the owner was not told: the unit fails, and its alert pages the owner."""
    w = Wire()
    w.tg_answer = lambda r: httpx.Response(401, json={"ok": False})
    w.po_answer = lambda r: httpx.Response(400, json={"status": 0})
    pages = runtime.Pages(
        Pager(w.alerts(tmp_path / "alerts-jobs")), lambda c: c.lower(), lambda e, **f: None, Environment.LIVE
    )
    _job_rig(monkeypatch, tmp_path, pages, jobs.OK)
    assert cli.main(["arm-window-check"]) == jobs.FAILED


def test_a_job_whose_page_is_only_spooled_exits_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both channels answer 503: the page is spooled, not lost, and the job's own spool is flushed only by the next
    job, hours later. The gateway never sees that spool, so the unit must fail and its alert page the owner."""
    w = Wire()
    w.tg_answer = lambda r: httpx.Response(503)
    w.po_answer = lambda r: httpx.Response(503)
    root = tmp_path / "alerts-jobs"
    pages = runtime.Pages(Pager(w.alerts(root)), lambda c: c.lower(), lambda e, **f: None, Environment.LIVE)
    _job_rig(monkeypatch, tmp_path, pages, jobs.OK)
    assert cli.main(["arm-window-check"]) == jobs.FAILED
    assert w.alerts(root).spool_count() > 0  # it waits there; the host's alert is what reaches the owner


def test_page_lost_clears_by_check_on_a_sub_second_clock(tmp_path: Path) -> None:
    """The gateway's clock has microseconds; the file's lost_at is written with them (to_utc_iso keeps them), so the
    time held in memory equals the file's and a later passing check still ends the loss without a restart."""
    r = Rig(tmp_path)
    r.arm()
    r.clock.sleep(0.123457)
    _lose_once(r)
    lost_at = dt.datetime.fromisoformat(json.loads((r.data / PAGE_LOST_FILE).read_text())["lost_at"])
    assert lost_at.microsecond != 0
    assert "PAGE_LOST" in r.gw.entries_off
    r.clock.sleep(60.5)
    r.verify_pager()
    r.gw.poll()
    assert "PAGE_LOST" not in r.gw.entries_off
