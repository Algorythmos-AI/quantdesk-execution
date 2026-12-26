"""The age of the broker view: the engine-state answer says when the broker's positions were last really read.

While the broker cannot be read, the gateway keeps the positions of the last good read and goes on answering, and
each answer's `as_of` is the time of the answer. So an answer an hour into an outage looks like one made on a fresh
read. `positions_read_at` is the time the last good positions read came back (UTC ISO-8601; the gateway's clock), and
null when this process has had none. It is never the time of the answer, of a read that failed, or of the clock read
that ends a view.

It is in the engine-state answer only: the published snapshot is a contract that refuses a key it does not know.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import contracts
from quantdesk_core.clock import to_utc_iso

from doubles.rig import OCC, Rig
from quantdesk_execution import gateway
from quantdesk_execution.broker.base import TransportError

OPTIONS, STOCKS = "options_clone", "gap_hunter"
KEY = "positions_read_at"
CAP_S = 10.0  # real seconds after which a held lock lets go by itself: a broken test fails, it never hangs


def _held(tmp_path: Path) -> Rig:
    """Armed, with an option position of `options_clone` whose stop rests; `gap_hunter` holds nothing."""
    r = Rig(tmp_path)
    r.arm()
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=OPTIONS, option=True, qty=1, limit=2.0, stop=1.5, max_loss=300)
    assert r.submit(doc).status == "accepted"
    r.b.fill(r.trade(doc).entry_cid, "2.00")
    r.gw.poll()
    r.gw.poll()
    assert r.pages == [] and r.gw.armed() and r.gw.reconcile_clean
    return r


def _later(r: Rig, seconds: float) -> None:
    r.clock.t += dt.timedelta(seconds=seconds)


def _good_poll(r: Rig) -> str:
    """One more poll whose broker reads all come back, five seconds later. The time of its positions read."""
    _later(r, 5)
    at = to_utc_iso(r.clock())
    r.gw.poll()
    return at


def _state(r: Rig, engine: str = OPTIONS) -> dict[str, Any]:
    st = r.gw.engine_state(engine)
    assert KEY in st, f"the engine-state answer does not say when the positions were read: {sorted(st)}"
    return st


def _unreadable() -> Any:
    raise TransportError("read timeout")


@pytest.mark.parametrize("engine", [OPTIONS, STOCKS])
def test_bva_the_answer_carries_the_time_of_the_last_positions_read_not_its_own(tmp_path: Path, engine: str) -> None:
    """For an engine that holds a position and for one that holds none: "nothing held" has an age too."""
    r = _held(tmp_path)
    read_at = _good_poll(r)
    _later(r, 3)  # the engine asks three seconds after that read
    st = _state(r, engine)
    assert st[KEY] == read_at != st["as_of"] == to_utc_iso(r.clock())
    assert dt.datetime.fromisoformat(st[KEY]).utcoffset() == dt.timedelta(0)
    assert len(st["positions"]) == (1 if engine == OPTIONS else 0)


@pytest.mark.parametrize("read", ["open_orders", "positions"])
def test_bva_while_the_broker_cannot_be_read_the_time_stays_that_of_the_last_good_read(
    tmp_path: Path, read: str
) -> None:
    """Whichever of the two lists fails, the old positions are kept, and so is the time they were read. The
    positions stay listed and `as_of` goes on; the difference is the age. The first good read ends it."""
    r = _held(tmp_path)
    read_at = _good_poll(r)
    real = getattr(r.b, read)
    setattr(r.b, read, _unreadable)
    for _ in range(4):
        _later(r, 20)
        r.gw.poll()
        st = _state(r)
        assert st[KEY] == read_at and st["as_of"] == to_utc_iso(r.clock())
        assert [p["occ"] for p in st["positions"]] == [OCC]  # the old positions, still given
    setattr(r.b, read, real)
    assert _good_poll(r) == _state(r)[KEY] != read_at


def test_fv1_with_the_account_alone_unread_the_time_is_that_of_the_last_closing_read(tmp_path: Path) -> None:
    r = _held(tmp_path)
    r.b.account = _unreadable  # type: ignore[method-assign]
    times = [_state(r)[KEY]]
    for _ in range(4):
        _later(r, 20)
        r.gw.poll()
        st = _state(r)
        assert [p["occ"] for p in st["positions"]] == [OCC]
        if r.gw._closing_at == r.gw.monotonic():  # read at this poll
            assert st[KEY] == to_utc_iso(r.clock())
        else:  # none was made: the time stays with the positions it dates
            assert st[KEY] == times[-1]
        times.append(st[KEY])
    assert len(set(times)) == 3  # both were met: two closing reads in 80 s


def test_bva_it_is_null_until_the_first_good_read(tmp_path: Path) -> None:
    r = Rig(tmp_path)
    assert _state(r)[KEY] is None  # no poll yet
    r.b.fail_reads = 1
    r.gw.poll()
    assert _state(r)[KEY] is None  # a poll whose read failed
    assert _good_poll(r) == _state(r)[KEY]


def test_bva_after_a_restart_with_no_broker_the_position_is_listed_and_the_time_is_null(tmp_path: Path) -> None:
    """The trade comes back from the disk, so the answer lists it. This process has not seen it at the broker."""
    r = _held(tmp_path)
    r.restart()
    r.b.account_verified = False  # as the adapter of a new process
    r.b.fail_reads = 1
    _later(r, 5)
    r.gw.poll()
    st = _state(r)
    assert [p["occ"] for p in st["positions"]] == [OCC] and st[KEY] is None
    assert _good_poll(r) == _state(r)[KEY]


def test_bva_a_slow_clock_read_does_not_make_the_positions_look_younger(tmp_path: Path) -> None:
    """The view reads the broker clock after the positions, and `reconcile.as_of` is taken when the whole view is in."""
    r = _held(tmp_path)
    real, took = r.b.clock, dt.timedelta(seconds=8)

    def slow_clock() -> Any:
        r.clock.t += took
        return real()

    _later(r, 31)  # the clock read is due again
    positions_back = r.clock()
    r.b.clock = slow_clock  # type: ignore[method-assign]
    r.gw.poll()
    st = _state(r)
    assert st["reconcile"]["as_of"] == to_utc_iso(positions_back + took)
    assert st[KEY] == to_utc_iso(positions_back)


@contextlib.contextmanager
def _lock_held(r: Rig) -> Iterator[None]:
    """The gateway lock, held by another thread until this block is left."""
    got, release = threading.Event(), threading.Event()

    def hold() -> None:
        with r.gw.lock:
            got.set()
            release.wait(CAP_S)

    holder = threading.Thread(target=hold, name="lock-holder", daemon=True)
    holder.start()
    assert got.wait(CAP_S)
    try:
        yield
    finally:
        release.set()
        holder.join(CAP_S)


def test_bva_a_kept_answer_carries_the_time_of_the_read_it_was_built_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An answer given from the kept state (B1) has a new `as_of` and nothing else new, this time included."""
    monkeypatch.setattr(gateway, "STATE_LOCK_S", 0.05)
    r = _held(tmp_path)
    read_at = _good_poll(r)
    with _lock_held(r):
        _later(r, 4)
        st = _state(r)
    assert st[KEY] == read_at and st["as_of"] == to_utc_iso(r.clock()) != read_at


def test_bva_the_snapshot_does_not_carry_it_and_still_passes_its_schema(tmp_path: Path) -> None:
    """Guard: the snapshot is built from the same state, and its contract refuses a key it does not know."""
    r = _held(tmp_path)
    _good_poll(r)
    doc = r.gw.snapshot_doc()
    assert KEY not in json.dumps(doc)
    assert not contracts.errors("snapshot", doc)
    (engine,) = [e for e in doc["engines"] if e["engine"] == OPTIONS]
    assert contracts.errors("snapshot", {**doc, "engines": [{**engine, KEY: None}]})  # why it is left out


def test_bva_it_is_the_only_key_added_to_the_answer(tmp_path: Path) -> None:
    """Guard: a released engine reads this answer. Every key it had is there, and there is one more."""
    r = _held(tmp_path)
    assert set(_state(r)) - {KEY} == {
        "schema", "as_of", "engine", "armed", "arm_expires_at", "disarmed_codes", "entries_off_codes",
        "broker_rejected_entries", "kill_state", "kill_unreadable", "budget_usd", "used_usd", "left_usd", "positions",
        "working_orders", "last_fills", "ledger_ok", "reconcile",
    }  # fmt: skip
