"""QP: the owner's quiet hours on core's real `Alerts` and `Pager`, down to what goes over the wire.

`QuietPages.install` replaces `post` on each of core's two channel objects (`Alerts.channels`). These tests fail if
core stops delivering through those objects (a page sent at once, and one sent later from the spool), renames
`channels`, or changes what a quiet message is. The rule itself is in test_quiet_pages.py."""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any
from urllib.parse import parse_qsl

import httpx
import pytest
from pydantic import SecretStr
from quantdesk_core import alerts as core_alerts
from quantdesk_core import pushover as core_pushover
from quantdesk_core.alerts import Alerts, PageLostError, Pager
from quantdesk_core.config import Environment
from quantdesk_core.pushover import PushoverTarget
from quantdesk_core.telegram import TelegramTarget

from doubles.fake_broker import ACCOUNT
from doubles.rig import Rig
from quantdesk_execution import runtime
from quantdesk_execution.config import ExecutionSecrets, Settings
from quantdesk_execution.quiet import MARK, RINGS, QuietHours, QuietPages

TG = TelegramTarget.of(SecretStr("4242:test-token-for-tests-only_x"), "-1007")  # test values, real shapes only
PO = PushoverTarget(SecretStr("t" * 30), SecretStr("u" * 30))
NIGHT = "22:00-07:00 Europe/Berlin"
IN = dt.datetime(2026, 12, 1, 23, 0, tzinfo=dt.UTC)
OUT = dt.datetime(2026, 12, 2, 12, 0, tzinfo=dt.UTC)

SILENT = {"pushover": -1, "telegram": True}  # Pushover's priority; Telegram's disable_notification
LOUD = {"pushover": 2, "telegram": False}
WARNINGS = {"STOP_UNDERSIZED"}  # listed, and priority 3: Telegram only


def _until(cond: Callable[[], bool], s: float = 3.0) -> bool:
    for _ in range(int(s / 0.01)):
        if cond():
            return True
        threading.Event().wait(0.01)
    return cond()


class Sent:
    """One request, as the phone would take it."""

    def __init__(self, req: httpx.Request) -> None:
        self.ch = "telegram" if "telegram" in req.url.host else "pushover"
        self.raw = req.content
        self.head = (req.method, str(req.url), req.headers["content-type"])
        if self.ch == "telegram":
            body = json.loads(req.content)
            self.sound: Any = body["disable_notification"]
            self.text: str = body["text"]
            self.extra: dict[str, str] = {}
        else:
            form = dict(parse_qsl(req.content.decode()))
            self.sound = int(form["priority"])
            self.text = f"{form['title']}\n{form['message']}"
            self.extra = {k: v for k, v in form.items() if k in ("retry", "expire")}


class Desk:
    """The gateway's pages from `runtime.Pages` to the wire, with the owner's hours, a clock and a trade state the test
    sets. The pager's threads tick fast, so a test waits milliseconds."""

    def __init__(self, root: Path, mp: pytest.MonkeyPatch, setting: str | None = NIGHT) -> None:
        self.root, self.at, self.holds = root, IN, False
        self.t = 1_800_000_000.0
        self.status = {"pushover": 200, "telegram": 200}
        self.fault: type[Exception] | None = None
        self.gate = threading.Event()
        self.gate.set()
        self.sent: list[Sent] = []
        self.quiet = QuietPages(QuietHours.parse(setting), lambda: self.at)
        self.quiet.may_hold = lambda: self.holds
        with mp.context() as m:
            m.setattr(Alerts, "from_secrets", staticmethod(self._from_secrets))
            self.alerts = self.quiet.install(runtime.pager_alerts(root, None, job=False))
        self.pager = Pager(self.alerts, tick_s=0.01, flush_every_s=0.01)
        self.logs: list[tuple[str, dict[str, Any]]] = []
        self.pages = runtime.Pages(
            self.pager,
            lambda c: runtime.page_key(c, IN),
            lambda e, **k: self.logs.append((e, k)),
            Environment.LIVE,
            ledger=root / runtime.PAGE_LEDGER,
            quiet=self.quiet,
        )

    def _from_secrets(self, root: Path, *a: Any, owner: str | None = None, **k: Any) -> Alerts:
        w = httpx.MockTransport(self._wire)
        return Alerts(
            root, TG, transport=w, pushover_target=PO, pushover_transport=w, clock=lambda: self.t, owner=owner
        )

    def _wire(self, req: httpx.Request) -> httpx.Response:
        self.gate.wait(5.0)
        s = Sent(req)
        self.sent.append(s)
        if self.fault is not None:
            raise self.fault("no route")
        code = self.status[s.ch]
        return httpx.Response(code, json={"ok": True, "status": 1} if code == 200 else {"ok": False, "status": 0})

    def settled(self, n: int) -> list[Sent]:
        assert _until(lambda: len(self.sent) >= n), [s.text for s in self.sent]
        time.sleep(0.05)  # nothing more follows
        assert len(self.sent) == n, [(s.ch, s.text) for s in self.sent]
        return self.sent

    def sounds(self, n: int = 2) -> dict[str, Any]:
        return {s.ch: s.sound for s in self.settled(n)[-2:]}

    def until_lost(self) -> None:
        assert _until(lambda: self.pager.lost == 1)

    def first(self, ch: str, text: str) -> Sent:
        assert _until(lambda: any(s.ch == ch and text in s.text for s in self.sent))
        return next(s for s in self.sent if s.ch == ch and text in s.text)

    def spool(self) -> list[dict[str, Any]]:
        d = self.root / "alerts" / "spool"
        out = []
        for f in [f for c in ("pushover", "telegram") for f in sorted((d / c).glob("*.json"))]:
            got: list[dict[str, Any]] = []

            def whole(f: Path = f, got: list[dict[str, Any]] = got) -> bool:
                try:
                    got.append(json.loads(f.read_text()))
                except FileNotFoundError:
                    pass  # sent and removed since it was listed
                except ValueError:
                    return False  # core writes it in place, and is at it: read it again
                return True

            assert _until(whole), f
            out += got
        return out

    def markers(self) -> int:
        return len(list((self.root / "alerts" / "spool" / ".p5").glob("*.json")))

    def latches(self) -> dict[str, Any]:
        try:
            return dict(json.loads((self.root / "alerts" / "state.json").read_text()))
        except OSError:
            return {}

    def close(self) -> None:
        self.gate.set()
        try:
            self.pager.close(1.0)
        except PageLostError:
            pass  # a test may leave a loss


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Desk]:
    d = Desk(tmp_path, monkeypatch)
    yield d
    d.close()


# ---- in the hours ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("code", sorted(RINGS - WARNINGS))
def test_qp_core_a_listed_page_rings_on_both_channels_with_a_trade_held(desk: Desk, code: str) -> None:
    desk.holds = True
    desk.pages.page(code)
    assert desk.sounds() == LOUD
    assert next(s for s in desk.sent if s.ch == "pushover").extra == {"retry": "60", "expire": "3000"}


@pytest.mark.parametrize("code", sorted(RINGS - WARNINGS))
def test_qp_core_a_listed_page_makes_no_sound_on_either_channel_with_nothing_held(desk: Desk, code: str) -> None:
    desk.pages.page(code)
    assert desk.sounds() == SILENT
    assert next(s for s in desk.sent if s.ch == "pushover").extra == {}  # no emergency that repeats


@pytest.mark.parametrize("holds", [True, False])
def test_qp_core_any_other_page_makes_no_sound_whatever_is_held(desk: Desk, holds: bool) -> None:
    desk.holds = holds
    desk.pages.page("LEASE_LOST")
    assert desk.sounds() == SILENT


def test_qp_core_a_trade_state_that_cannot_be_read_rings(desk: Desk) -> None:
    desk.quiet.may_hold = None
    desk.pages.page("PROTECT_MISSING_T1")
    assert desk.sounds() == LOUD


def test_qp_core_the_words_of_a_silent_page_still_say_urgent_on_both(desk: Desk) -> None:
    desk.pages.page("LEASE_LOST")
    text = {s.ch: s.text for s in desk.settled(2)}
    assert text["pushover"] == "QuantDesk URGENT: QD execution\nexecution: lease_lost"
    # core puts its own word for a silent message first: ours is the next
    assert text["telegram"] == "QuantDesk INFO: URGENT, sent without sound: QD execution\nexecution: lease_lost"


@pytest.mark.parametrize(
    ("code", "label", "n"), [("ORDER_EVENTS_UNDELIVERED", "ALERT", 2), ("STOP_MOVE_WAITING_T1", "NOTICE", 1)]
)
def test_qp_core_the_lower_priorities_make_no_sound_either_and_keep_their_word(
    desk: Desk, code: str, label: str, n: int
) -> None:
    desk.holds = True
    desk.pages.page(code)
    sent = desk.settled(n)
    assert all(s.sound == SILENT[s.ch] for s in sent) and all(label in s.text.splitlines()[0] for s in sent)


def test_qp_core_a_stop_for_too_few_lots_makes_a_sound_on_the_one_channel_a_warning_goes_to(desk: Desk) -> None:
    """STOP_UNDERSIZED is a warning (priority 3): core sends those to Telegram only, in the hours and outside them."""
    assert {c for c in RINGS if runtime.page_priority(c) < 5} == WARNINGS
    desk.pages.page("STOP_UNDERSIZED_T2")
    assert desk.sounds(1) == {"telegram": SILENT["telegram"]}  # nothing is held
    desk.holds = True
    desk.pages.page("STOP_UNDERSIZED_T2")
    assert desk.sounds(2) == {"telegram": LOUD["telegram"]}


# ---- outside them, or without them -----------------------------------------------------------------------------------
CODES = ("LEASE_LOST", "PROTECT_MISSING_T1", "ORDER_EVENTS_UNDELIVERED", "STOP_UNDERSIZED_T2")


@pytest.mark.parametrize("code", CODES)
@pytest.mark.parametrize("holds", [True, False])
@pytest.mark.parametrize(
    ("setting", "at"),
    [(NIGHT, OUT), (None, IN), ("22-07 Europe/Berlin", IN), ("22:00-07:00 Europe/Nowhere", IN)],
    ids=["outside", "missing", "malformed", "no such zone"],
)
def test_qp_core_outside_the_hours_and_with_no_usable_setting_each_request_is_core_s_own_byte_for_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str | None, at: dt.datetime, holds: bool, code: str
) -> None:
    got = []
    for name, s in (("ours", setting), ("core", None)):
        (tmp_path / name).mkdir()
        d = Desk(tmp_path / name, monkeypatch, s)
        d.at, d.holds = at, holds
        d.pages.page(code)
        d.settled(1 if runtime.page_priority(code) < 4 else 2)
        got.append(sorted((x.ch, x.raw) for x in d.sent))
        d.close()
    assert got[0] == got[1]


@pytest.mark.parametrize("setting", [None, "nonsense"])
def test_qp_core_with_no_usable_setting_core_s_channels_are_not_touched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str | None
) -> None:
    d = Desk(tmp_path, monkeypatch, setting)
    assert not d.quiet.on and all("post" not in vars(c) for c in d.alerts.channels)
    d.close()


# ---- a page that becomes danger the same night -----------------------------------------------------------------------
def test_qp_core_a_silent_page_that_becomes_danger_rings_in_the_same_half_hour_and_one_resolve_ends_both(
    desk: Desk,
) -> None:
    desk.pages.page("SHORT_POSITION")
    assert desk.sounds() == SILENT
    desk.holds = True
    assert desk.pages.rings_now("SHORT_POSITION")
    desk.pages.page("SHORT_POSITION")
    assert desk.sounds(4) == LOUD
    plain = runtime.page_key("SHORT_POSITION", IN)
    assert _until(lambda: sum(bool(v["firing"]) for v in desk.latches().values()) == 4)
    assert {k.partition("|")[2].rpartition("@")[0] for k in desk.latches()} == {plain, plain + MARK}
    desk.pages.resolve("SHORT_POSITION")
    last = desk.settled(5)[-1]  # one word that it cleared, not two
    assert (last.ch, last.sound) == ("telegram", True) and last.text.endswith("execution: short_position cleared")
    assert not any(v["firing"] for v in desk.latches().values())


def test_qp_core_a_silent_page_waiting_in_the_spool_does_not_hold_back_the_one_that_rings(desk: Desk) -> None:
    desk.status = {"pushover": 503, "telegram": 503}
    desk.pages.page("SHORT_POSITION")
    assert _until(lambda: len(desk.spool()) == 2)
    desk.status = {"pushover": 200, "telegram": 200}
    desk.holds = True
    n = len(desk.sent)
    desk.pages.page("SHORT_POSITION")
    assert _until(lambda: any(s.ch == "pushover" and s.sound == 2 for s in desk.sent[n:]))
    assert _until(lambda: any(s.ch == "telegram" and s.sound is False for s in desk.sent[n:]))


# ---- the spool -------------------------------------------------------------------------------------------------------
def _spooled(desk: Desk, code: str, monkeypatch: pytest.MonkeyPatch, minutes: float) -> None:
    """`code` paged while nothing gets through, and the channels back `minutes` later."""
    desk.status = {"pushover": 503, "telegram": 503}
    desk.pages.page(code)
    assert _until(lambda: len(desk.spool()) == 2)
    later = dt.datetime.now(dt.UTC) + dt.timedelta(minutes=minutes)
    monkeypatch.setattr(core_alerts, "_now", lambda: later)
    desk.sent.clear()
    desk.status = {"pushover": 200, "telegram": 200}
    desk.t += 60 * minutes


def _taken(desk: Desk) -> dict[str, Any]:
    assert _until(lambda: not desk.spool())
    return {s.ch: s.sound for s in desk.sent if s.text.endswith(("lease_lost", "protect_missing_t1"))}


def test_qp_core_the_spooled_copy_of_a_silent_page_is_the_page_core_made(desk: Desk) -> None:
    desk.status = {"pushover": 503, "telegram": 503}
    desk.pages.page("LEASE_LOST")
    assert _until(lambda: len(desk.spool()) == 2) and desk.markers() == 1
    for m in desk.spool():
        assert (m["priority"], m["title"], m["message"]) == (5, "QD execution", "execution: lease_lost")
        assert "stale" not in m


def test_qp_core_a_page_spooled_in_the_hours_and_sent_in_them_makes_no_sound(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    _spooled(desk, "LEASE_LOST", monkeypatch, 1)
    assert _taken(desk) == SILENT


def test_qp_core_a_page_spooled_in_the_hours_and_sent_after_them_goes_as_core_sends_it(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.at = OUT  # by the time it can be sent; the key was made in the hours
    _spooled(desk, "LEASE_LOST", monkeypatch, 480)
    assert _taken(desk) == {"pushover": 1, "telegram": False}  # core's own form for an old emergency


def test_qp_core_a_danger_spooled_in_the_hours_rings_when_it_gets_through_though_nothing_is_held_by_then(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.holds = True
    _spooled(desk, "PROTECT_MISSING_T1", monkeypatch, 1)
    desk.holds = False  # `post` asks the gateway nothing: what was decided when it was raised stands
    assert _taken(desk) == LOUD


# ---- a silent page that is lost is lost ------------------------------------------------------------------------------
def test_qp_core_a_silent_page_both_channels_refuse_is_lost_once_and_stops_entries(desk: Desk, tmp_path: Path) -> None:
    r = Rig(tmp_path / "rig")
    r.arm()
    r.gw.pager_check = desk.pages.check
    desk.status = {"pushover": 400, "telegram": 401}
    desk.pages.page("LEASE_LOST")
    assert {s.ch: s.sound for s in desk.settled(2)} == SILENT
    assert _until(lambda: desk.pager.lost == 1) and not desk.spool() and desk.markers() == 0
    res = r.submit(r.intent())
    assert res.status == "refused" and res.codes[0] == "PAGE_LOST"
    r.gw.poll()
    assert "PAGE_LOST" in r.gw.entries_off and desk.pager.lost == 1


def test_qp_core_a_silent_page_nobody_took_in_60_s_is_lost(desk: Desk) -> None:
    desk.status = {"pushover": 503, "telegram": 503}
    desk.pages.page("LEASE_LOST")
    assert _until(lambda: desk.markers() == 1 and len(desk.spool()) == 2)
    desk.t += 61
    assert _until(lambda: desk.pager.lost == 1)
    with pytest.raises(PageLostError):
        desk.pages.check()


def test_qp_core_a_silent_page_and_the_same_page_ringing_are_two_pages_each_lost_once(desk: Desk) -> None:
    desk.status = {"pushover": 400, "telegram": 401}
    desk.pages.page("SHORT_POSITION")
    assert _until(lambda: desk.pager.lost == 1)
    with pytest.raises(PageLostError):
        desk.pages.check()
    desk.pages.check()  # told once
    desk.holds = True
    desk.pages.page("SHORT_POSITION")
    assert _until(lambda: desk.pager.lost == 2)
    with pytest.raises(PageLostError):
        desk.pages.check()
    desk.pages.check()
    rows = [json.loads(x) for x in (desk.root / runtime.PAGE_LEDGER).read_text().splitlines()]
    assert [(r["event"], r["code"], r["priority"]) for r in rows] == [("page", "SHORT_POSITION", 5)] * 2


def test_qp_core_a_channel_that_refuses_our_key_is_held_after_a_silent_page_too(desk: Desk) -> None:
    desk.status["pushover"] = 401
    desk.pages.page("LEASE_LOST")
    assert _until((desk.root / "alerts" / "spool" / "pushover" / ".held").exists)


def test_qp_core_a_silent_page_that_gets_no_answer_is_tried_later_and_never_sent_a_second_time_with_sound(
    desk: Desk,
) -> None:
    desk.fault = httpx.ConnectTimeout
    desk.pages.page("LEASE_LOST")
    assert _until(lambda: len(desk.spool()) == 2)
    assert {(s.ch, s.sound) for s in desk.sent} == {("pushover", -1), ("telegram", True)}
    assert sum(s.ch == "pushover" for s in desk.sent) == 1


@pytest.mark.parametrize("fault", ["in the client", "after it went out", "in reading the answer"])
def test_qp_core_an_error_once_the_request_is_with_the_client_never_leads_to_a_second_page_with_sound(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    """Whatever the error, the page may have gone out: it waits in the spool, and nothing rings after it."""
    client: Any = desk.alerts.channels[0].client  # type: ignore[attr-defined]
    real, tries = client.post, [0]

    def failing(*a: Any, **k: Any) -> Any:
        tries[0] += 1
        if fault != "in the client":
            real(*a, **k)
        raise TypeError("no error of httpx")

    def unread(_r: Any) -> str:
        raise RuntimeError("no answer that can be read")

    if fault == "in reading the answer":
        monkeypatch.setattr(core_pushover, "classify", unread)
    else:
        monkeypatch.setattr(client, "post", failing)
    desk.pages.page("LEASE_LOST")
    assert _until(lambda: len(desk.spool()) == 1 and any(s.ch == "telegram" for s in desk.sent))
    assert [s.sound for s in desk.sent if s.ch == "pushover"] == ([] if fault == "in the client" else [-1])
    assert tries == [0 if fault == "in reading the answer" else 1]
    assert all(s.sound == SILENT[s.ch] for s in desk.sent)


@pytest.mark.parametrize("code", ["LEASE_LOST", "SHORT_POSITION"])
def test_qp_core_a_lost_silent_page_leaves_the_ledger_lines_a_lost_ringing_one_leaves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    """The clean-night rule asks the ledger for a `lost` line: one loss heard is one, with the hours and without."""
    rows = []
    for name, setting in (("hours", NIGHT), ("none", None)):
        (tmp_path / name).mkdir()
        d = Desk(tmp_path / name, monkeypatch, setting)
        d.status = {"pushover": 400, "telegram": 401}
        d.pages.page(code)
        d.until_lost()
        d.status = {"pushover": 200, "telegram": 200}
        d.pages.page("ARMED")  # the next page hears of it
        lines = [json.loads(x) for x in (d.root / runtime.PAGE_LEDGER).read_text().splitlines()]
        rows.append([(x["event"], x["code"], x["priority"], x["outcome"]) for x in lines])
        d.close()
    assert rows[0] == rows[1] and [r[0] for r in rows[0]].count("lost") == 1


def test_qp_core_a_restarted_gateway_ends_both_pages_with_one_word(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = Desk(tmp_path, monkeypatch)
    first.pages.page("SHORT_POSITION")
    first.settled(2)
    first.holds = True
    first.pages.page("SHORT_POSITION")
    first.settled(4)
    assert _until(lambda: sum(bool(v["firing"]) for v in first.latches().values()) == 4)
    first.close()
    again = Desk(tmp_path, monkeypatch)
    again.pages.resolve("SHORT_POSITION")
    assert [s.ch for s in again.settled(1)] == ["telegram"]
    assert len(again.latches()) == 4 and not any(v["firing"] for v in again.latches().values())
    again.close()


@pytest.mark.parametrize("minutes", [0, 480])
def test_qp_core_the_silent_request_to_pushover_is_core_s_own_but_for_its_priority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, minutes: int
) -> None:
    got = []
    for name, setting in (("ours", NIGHT), ("core", None)):
        (tmp_path / name).mkdir()
        with monkeypatch.context() as m:
            d = Desk(tmp_path / name, monkeypatch, setting)
            if minutes:
                _spooled(d, "LEASE_LOST", m, minutes)
            else:
                d.pages.page("LEASE_LOST")
            s = d.first("pushover", "lease_lost")
            d.close()
        got.append((s, {k: v for k, v in parse_qsl(s.raw.decode()) if k not in ("priority", "retry", "expire")}))
    assert (got[0][0].sound, got[1][0].sound) == (-1, 1 if minutes else 2)
    assert got[0][0].head == got[1][0].head and got[0][1].keys() == got[1][1].keys()
    assert {k: re.sub(r"\d", "0", v) for k, v in got[0][1].items()} == {
        k: re.sub(r"\d", "0", v) for k, v in got[1][1].items()
    }  # the note of a late page carries the minute it was raised


# ---- core's own notices, and keys that are not ours ------------------------------------------------------------------
@pytest.mark.parametrize("code", ["LEASE_LOST", "PROTECT_MISSING_T1"])
def test_qp_core_the_notice_that_a_channel_did_not_take_a_page_makes_no_sound(desk: Desk, code: str) -> None:
    desk.holds = True
    desk.status["telegram"] = 401
    desk.pages.page(code)
    sent = desk.settled(3)
    page = next(s for s in sent if s.ch == "pushover" and code.lower() in s.text)
    notice = next(s for s in sent if "did not accept a page" in s.text)
    assert (page.sound, notice.ch, notice.sound) == (2 if code in ("PROTECT_MISSING_T1",) else -1, "pushover", -1)
    assert "ALERT" in notice.text


@pytest.mark.parametrize(
    "key",
    [
        "k",
        "lease_lost",
        "lease_lost:2026-13-45",
        "md:lease_lost:2026-12-01",
        "qd:other:2026-12-01",
        "Lease_Lost:2026-12-01",
        "x@quiet",
    ],
)
def test_qp_core_a_key_that_is_not_one_of_ours_rings(desk: Desk, key: str) -> None:
    desk.pager.fire(key, "QD execution", "execution: something", 5)
    assert desk.sounds() == LOUD


@pytest.mark.parametrize("held", [True, False])
def test_qp_core_a_code_on_neither_list_rings_with_a_trade_held(desk: Desk, held: bool) -> None:
    desk.holds = held
    desk.pages.page("BRAND_NEW_T4")
    assert desk.sounds() == (LOUD if held else SILENT)


def test_qp_core_a_clock_that_fails_rings_and_the_page_goes_out_once(desk: Desk) -> None:
    def broken() -> dt.datetime:
        raise OSError("no clock")

    desk.quiet._now = broken
    desk.pages.page("LEASE_LOST")
    assert desk.sounds() == LOUD


# ---- nothing of it is in a poll's way --------------------------------------------------------------------------------
def test_qp_core_a_page_is_queued_at_once_while_both_channels_hang(desk: Desk) -> None:
    desk.gate.clear()
    t0 = time.monotonic()
    for code in ("LEASE_LOST", "PROTECT_MISSING_T1", "SHORT_POSITION"):
        desk.pages.page(code)
        desk.pages.rings_now(code)
    assert time.monotonic() - t0 < 0.5 and desk.sent == []


# ---- who reads the keys ----------------------------------------------------------------------------------------------
# the host's evening command takes a page's code, date and channel out of core's delivery latches with this pattern and
# passes over every key that does not fit (quantdesk-infra bin/qd-rehearsal): a disarm whose page it does not see is a
# failed night
HOST = re.compile(r"(pushover|telegram|relay)[|]([a-z0-9_]{1,64}):(20[0-9]{2}-[01][0-9]-[0-3][0-9])@[0-9]{1,12}")


@pytest.mark.parametrize("holds", [True, False])
@pytest.mark.parametrize("code", ["DISARMED_LATCH", "LEASE_LOST", "LATCH_UNPROTECTED", "PROTECT_MISSING_T1"])
def test_qp_core_the_host_finds_every_silent_page_off_the_list_and_every_one_that_rang(
    desk: Desk, code: str, holds: bool
) -> None:
    desk.holds = holds
    desk.pages.page(code)
    desk.settled(2)
    assert _until(lambda: len(desk.latches()) == 2)
    seen = [m for m in map(HOST.fullmatch, desk.latches()) if m]
    listed_and_flat = not holds and code in ("LATCH_UNPROTECTED", "PROTECT_MISSING_T1")  # the marked key: passed over
    assert {(m[2].upper(), m[3]) for m in seen} == (set() if listed_and_flat else {(code, "2026-12-01")})


# ---- the jobs ---------------------------------------------------------------------------------------------------------
def test_qp_core_a_job_never_knows_that_nothing_is_held_so_its_listed_pages_ring(desk: Desk, tmp_path: Path) -> None:
    r = Rig(tmp_path / "rig")
    r.build(job=True)
    desk.quiet.may_hold = r.gw.may_hold
    desk.pages.page("EOD_NOT_FLAT")
    assert desk.sounds() == LOUD
    desk.pages.page("ARM_WINDOW_NOT_READY")  # a night that does not arm
    assert desk.sounds(4) == SILENT


# ---- the start --------------------------------------------------------------------------------------------------------
def _build(tmp_path: Path, mp: pytest.MonkeyPatch, setting: str | None, *, job: bool) -> tuple[Any, runtime.Pages]:
    policy = tmp_path / "policy" / "accounts.json"
    policy.parent.mkdir(exist_ok=True)
    policy.write_text(json.dumps({"env": "live", "allow": {"live-main": ACCOUNT}, "deny": ["PA3VG00001"]}))
    secrets = type("S", (), {"qd_execution_db_password": SecretStr("x"), "qd_publish_key": SecretStr("x")})()
    mp.setattr(ExecutionSecrets, "load", classmethod(lambda _c: secrets))
    mp.setattr(runtime, "read_broker_keys", lambda _env: (SecretStr("k"), SecretStr("k")))

    def from_secrets(root: Path, *a: Any, owner: str | None = None, **k: Any) -> Alerts:
        w = httpx.MockTransport(lambda _r: httpx.Response(503))
        return Alerts(root, TG, transport=w, pushover_target=PO, pushover_transport=w, owner=owner)

    mp.setattr(Alerts, "from_secrets", staticmethod(from_secrets))
    env = {"QD_DATA": str(tmp_path), "QD_CONTROL": str(tmp_path), "QD_ACCOUNT_REF": "live-main"}
    if setting is not None:
        env["QD_QUIET_HOURS"] = setting
    gw, _b, _s, pages = runtime.build(Settings.from_environ(env), {}, job=job)
    return gw, pages


@pytest.mark.parametrize(("at", "now"), [(IN, True), (OUT, False)], ids=["in the hours", "outside"])
@pytest.mark.parametrize("job", [False, True])
def test_qp_core_the_service_and_the_jobs_are_built_with_the_rule_and_the_gateway_s_own_answer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    job: bool,
    at: dt.datetime,
    now: bool,
) -> None:
    monkeypatch.setattr(runtime, "utcnow", lambda: at)
    gw, pages = _build(tmp_path, monkeypatch, NIGHT, job=job)
    assert pages.quiet is not None and pages.quiet.on and pages.quiet.may_hold == gw.may_hold
    assert gw.rings_now == pages.rings_now
    assert pages.quiet.danger("PROTECT_MISSING_T1") is True  # no view of the broker yet
    line = next(x for x in map(json.loads, capsys.readouterr().out.splitlines()) if x["event"] == "quiet_hours")
    assert (
        line["state"] == "on"
        and line["quiet_now"] is now
        and "Berlin" not in json.dumps(line)
        and "22:00" not in json.dumps(line)
    )
    pages.close(1.0)


@pytest.mark.parametrize(("setting", "state"), [(None, "unset"), ("", "unset"), ("22-07", "unreadable")])
def test_qp_core_the_start_goes_on_as_usual_without_a_usable_setting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    setting: str | None,
    state: str,
) -> None:
    _gw, pages = _build(tmp_path, monkeypatch, setting, job=False)
    assert pages.pager is not None and pages.quiet is not None and not pages.quiet.on
    out = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert [(x["state"], x["quiet_now"]) for x in out if x["event"] == "quiet_hours"] == [(state, False)]
    pages.close(1.0)


@pytest.mark.parametrize("change", ["quiet form", "channels", "post", "the client", "a channel we do not know"])
def test_qp_core_a_core_the_rule_does_not_fit_starts_as_usual_and_rings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], change: str
) -> None:
    if change == "quiet form":
        monkeypatch.setattr(core_pushover, "QUIET", MappingProxyType({"priority": 0}))
    elif change == "channels":
        real = Alerts.__init__

        def renamed(self: Alerts, *a: Any, **k: Any) -> None:
            real(self, *a, **k)
            self.__dict__["routes"] = self.__dict__.pop("channels")

        monkeypatch.setattr(Alerts, "__init__", renamed)
        monkeypatch.setattr(Alerts, "channels_configured", property(lambda _s: ("pushover", "telegram")))
    elif change == "post":
        monkeypatch.setattr(core_alerts.TelegramChannel, "post", None)
    elif change == "the client":
        monkeypatch.setattr(
            core_alerts, "http_client", lambda *_a, **_k: SimpleNamespace(post=None, close=lambda: None)
        )
    else:
        monkeypatch.setattr(core_alerts.TelegramChannel, "name", "carrier")
    _gw, pages = _build(tmp_path, monkeypatch, NIGHT, job=False)
    assert pages.pager is not None and pages.quiet is not None and pages.quiet.on is False
    assert pages.quiet.suffix("PROTECT_MISSING_T1") == ""
    for c in getattr(pages.pager.alerts, "channels", ()):
        assert "post" not in vars(c)  # what was set on the first channel is taken back
    out = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert [(x["state"], x["quiet_now"]) for x in out if x["event"] == "quiet_hours"] == [("not_set", False)]


def test_qp_core_what_core_calls_quiet_is_pinned() -> None:
    assert dict(core_pushover.QUIET) == {"priority": -1}
