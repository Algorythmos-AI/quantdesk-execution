"""DB-2 and DB-3 when nobody has asked the store for a while: the age of the last good renewal decides, whatever the row
says. Renewals are asked at the start of a poll, and a poll of a slow broker can take a minute."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC
from quantdesk_execution.lease.lease import Held, Lease, LeaseError, LeaseLockHeld
from unit.test_database_lost import WINDOW_S, Sim


def _lock_held(s: Sim, on: bool = True) -> None:
    """An old session of ours holds the lock: the row reads as ours, and no renewal is granted."""
    real = type(s.store).acquire

    def acquire(ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        if on:
            raise LeaseLockHeld(int(s.store.rows[ref][1]))
        return real(s.store, ref, holder, ttl)

    s.store.acquire = acquire  # type: ignore[method-assign,assignment]


def _renewals(s: Sim) -> list[float]:
    """When each renewal was asked."""
    seen: list[float] = []
    real = s.store.acquire

    def acquire(ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        seen.append(s.r.clock().timestamp())
        return real(ref, holder, ttl)

    s.store.acquire = acquire  # type: ignore[method-assign,assignment]
    return seen


def _exit(s: Sim, kind: str = "exit") -> Any:
    doc = s.r.intent(kind, engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
    return s.r.submit(doc)


# ---- an entry ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("age_s", "refused"), [(44.9, False), (45.0, True), (100.0, True)])
def test_db2_an_entry_is_refused_from_45_s_after_the_last_good_renewal_whatever_the_row_says(
    age_s: float, refused: bool
) -> None:
    now = [0.0]

    class Row:
        def acquire(self, ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
            now[0] += 5.0  # the age counts from its start
            return Held(3, dt.datetime.now(dt.UTC))

        def current(self, ref: str) -> tuple[str, int, bool] | None:
            return "me", 3, True

    lease = Lease(Row(), "live-main", "me", monotonic=lambda: now[0])
    assert lease.acquire()
    now[0] = age_s
    if refused:
        with pytest.raises(LeaseError):
            lease.assert_held()
    else:
        lease.assert_held()
    lease.assert_may_reduce()  # what reduces risk goes on


def test_db2_no_entry_goes_out_late_beside_a_store_that_can_be_read(tmp_path: Path) -> None:
    s = Sim(tmp_path, trade=False)
    s.lose()
    s.store.down = False
    _lock_held(s)
    s.run(44)
    placed = len(s.r.b.placed)
    s.r.quotes.set(OCC, "1.95", "2.05")
    s.call_s = lambda _age, name: 2.0 if name == "account" else 0.2  # asked before 45 s, sent after it
    doc = s.r.intent(engine="options_clone", option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    res = s.r.submit(doc)
    assert s.age >= 45 and res.status == "refused" and "LEASE_NOT_HELD" in res.codes, res.codes
    assert len(s.r.b.placed) == placed


# ---- a stop ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("call_s", [7.0, 5.0, 10.0])
@pytest.mark.parametrize("kind", ["exit", "flatten", "kill"])
def test_db3_no_stop_goes_after_the_cut_off_when_the_renewal_was_not_asked_for_a_while(
    tmp_path: Path, kind: str, call_s: float
) -> None:
    s = Sim(tmp_path, call_s=call_s)
    s.lose()
    s.store.down = False
    _lock_held(s)
    if kind == "kill":
        s.r.kill(3, "options_clone")
        s.poll()
    else:
        _exit(s, kind)
    s.run(WINDOW_S + 60)
    assert not [a for a in s.sent("cancel", "stop") + s.sent("place", "limit") if a >= 70]
    assert s.stop_rests()


def test_db3_the_renewal_asked_right_then_fails_at_once_in_a_turn_that_has_used_its_time(tmp_path: Path) -> None:
    s = Sim(tmp_path, call_s=7.0)
    s.r.gw.poll()
    s.log.clear()
    s.call_s = lambda _age, _name: 0.0
    with s.r.gw.lock, s.r.gw.lease.turn():
        s.store.down = s.store.spent = True
        s.r.clock.t += dt.timedelta(seconds=71 - s.age)
        before = s.age
        s.r.oms.flatten(s.t, "KILL_3", s.r.gw.positions, s.r.gw.open_orders)
        assert s.age == before
    assert s.log == [] and s.stop_rests()


@pytest.mark.parametrize("kind", ["exit", "flatten"])
def test_db3_a_renewal_granted_right_then_lets_the_exit_go_on(tmp_path: Path, kind: str) -> None:
    s = Sim(tmp_path)
    s.sells_fill = True
    s.r.gw.poll()
    s.r.clock.t += dt.timedelta(seconds=80 - s.age)
    asked = _renewals(s)
    _exit(s, kind)
    assert len(asked) == 1 and s.t.state == "closed"


@pytest.mark.parametrize("who", ["exit", "cancel"])
def test_db3_a_renewal_refused_right_then_takes_no_stop_away(tmp_path: Path, who: str) -> None:
    """The row still read as ours a moment before; the renewal then finds another holder in it."""
    s = Sim(tmp_path)
    s.r.gw.poll()
    s.log.clear()
    s.r.clock.t += dt.timedelta(seconds=80 - s.age)

    def acquire(ref: str, _holder: str, ttl: dt.timedelta) -> Held | None:
        s.store.rows[ref] = ["execution.other", 9, s.r.clock() + ttl]
        return None

    s.store.acquire = acquire  # type: ignore[method-assign,assignment]
    if who == "exit":
        _exit(s, "flatten")
    else:
        assert not s.r.sender.cancel(s.t.stop_broker_id)
    s.poll()
    assert s.log == [] and s.stop_rests()


def test_db3_an_ordinary_day_asks_for_no_renewal_more(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.sells_fill = True
    asked = _renewals(s)
    for _ in range(15):
        s.poll()
    _exit(s, "flatten")
    for _ in range(15):
        s.poll()
    assert s.t.state == "closed" and len(asked) == 30
