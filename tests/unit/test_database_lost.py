"""DB-2 to DB-6: the lease store (the database) is lost while the gateway is armed or holds a trade.

The gateway may reduce risk for 110 s after the start of its last good renewal, and not a second longer. So a trade is
closed from 45 s on, no stop is cancelled and no sell sent once there is no longer time to undo it, and by the end of
the window the stop rests again, read back at the broker. The clock here is simulated: every broker call and every
failed renewal takes the time the test gives it, and the gateway's loop waits 2 s between polls, as `serve` does."""

from __future__ import annotations

import contextlib
import datetime as dt
import itertools
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from doubles.rig import OCC, Clock, MemoryLeaseStore, Rig
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.base import BrokerRejected, TransportError
from quantdesk_execution.lease.lease import Held, Lease, LeaseError
from quantdesk_execution.oms.manager import OmsConfig

WINDOW_S = 110.0
CODE = "DATABASE_LOST"
LATCH = "database_lost"


class Store(MemoryLeaseStore):
    """A frozen database: the first call of a poll that fails takes `fail_s`, the rest of that poll's fail at once
    (lease/bounded.py)."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(clock)
        self.fail_s = 2.0
        self.spent = False
        self.good_at = clock().timestamp()

    @contextlib.contextmanager
    def turn(self) -> Iterator[None]:
        self.spent = False
        yield

    def _fail(self) -> None:
        if self.down and not self.spent:
            self.spent = True
            self.clock.t += dt.timedelta(seconds=self.fail_s)

    def acquire(self, account_ref: str, holder: str, ttl: dt.timedelta) -> Held | None:
        at = self.clock().timestamp()
        self._fail()
        got = super().acquire(account_ref, holder, ttl)
        self.good_at = at
        return got

    def current(self, account_ref: str) -> tuple[str, int, bool] | None:
        self._fail()
        return super().current(account_ref)


CALLS = (
    "account",
    "open_orders",
    "positions",
    "position",
    "clock",
    "get",
    "get_by_client_id",
    "orders_since",
    "place",
    "cancel",
)


class Sim:
    """One option trade of `lots`, bought and under its stop, with production's waits. `call_s(age, name)` is how long
    a broker call started at that age of the outage takes; the broker acts on it at its end."""

    def __init__(self, tmp: Path, *, lots: int = 1, trade: bool = True, call_s: float = 0.2, now: Any = None) -> None:
        kw = {} if now is None else {"now": now}
        self.r = r = Rig(tmp, cfg=OmsConfig(), **kw)
        self.store = Store(r.clock)
        r.lease_store = self.store
        r.build()
        r.sender.confirm_polls = 20
        self.log: list[tuple[float, str, str]] = []  # (age, what, how): what reached the broker, at its arrival
        self.lost_at: float | None = None
        self.call_s: Callable[[float, str], float] = lambda _age, _name: call_s
        self.sells_fill = False
        self.land_s = 0.0  # how long a cancel takes to land after the broker took it
        self._landing: list[tuple[float, str]] = []
        self.at: list[tuple[float, Callable[[], None]]] = []
        r.arm(per_trade_max_loss_usd=500)  # room for two contracts
        self.t: Any = None
        self.doc: Any = None
        if trade:
            r.quotes.set(OCC, "1.95", "2.05")
            self.doc = r.intent(engine="options_clone", option=True, qty=lots, limit=2.0, stop=1.5, max_loss=500)
            res = r.submit(self.doc)
            assert res.status == "accepted", res.codes
            self.t = r.trade(self.doc)
            r.b.fill(self.t.entry_cid, "2.00")
            r.gw.poll()
            assert self.stop_rests(lots)
        for name in CALLS:
            self._wrap(name)

    def _wrap(self, name: str) -> None:
        real = getattr(self.r.b, name)

        def call(*a: Any, **k: Any) -> Any:
            self.r.clock.t += dt.timedelta(seconds=self.call_s(self.age, name))
            self.land()
            if name == "place":
                self.log.append((self.age, "place", f"{a[0].type} {a[0].qty}"))
            elif name == "cancel":
                rec = self.r.b.orders.get(a[0])
                self.log.append((self.age, "cancel", rec.type if rec is not None else "?"))
                if self.land_s and rec is not None and statuses.can_fill(rec.status):
                    self._landing.append((self.age + self.land_s, a[0]))
                    return None
            out = real(*a, **k)
            if name == "place" and self.sells_fill and a[0].type == "limit" and a[0].side == "sell":
                self.r.b.fill(a[0].client_order_id, str(a[0].limit_price))
            return out

        setattr(self.r.b, name, call)

    def land(self) -> None:
        due = [x for x in self._landing if x[0] <= self.age]
        self._landing = [x for x in self._landing if x[0] > self.age]
        for _, oid in due:
            self.r.b._cancel_now(self.r.b.orders[oid])

    @property
    def age(self) -> float:
        """Seconds since the start of the last good renewal."""
        return self.r.clock().timestamp() - self.store.good_at

    def lose(self) -> None:
        """One good poll, then the database is gone."""
        self.r.beat()
        self.r.gw.poll()
        self.log.clear()
        self.store.down = True

    def poll(self) -> None:
        while self.at and self.at[0][0] <= self.age:
            self.at.pop(0)[1]()
        self.r.beat()
        self.r.gw.poll()
        self.r.clock.t += dt.timedelta(seconds=2)
        self.land()

    def run(self, until: float) -> None:
        end = self.r.clock().timestamp() + until - self.age
        while self.r.clock().timestamp() < end:
            self.poll()

    def run_for(self, seconds: float) -> None:
        end = self.r.clock().timestamp() + seconds
        while self.r.clock().timestamp() < end:
            self.poll()

    def poll_until(self, seen: Callable[[], bool]) -> None:
        for _ in range(40):
            if seen():
                return
            self.poll()
        raise AssertionError("not seen in 40 polls")

    # ---- what the broker shows
    def working(self, kind: str) -> list[Any]:
        return [x for x in self.r.b.working(OCC) if x.type == kind and x.side == "sell"]

    def stop_rests(self, lots: int = 1) -> bool:
        return sum(x.qty - x.filled for x in self.working("stop")) == lots and not self.working("limit")

    def sent(self, what: str, how: str = "") -> list[float]:
        return [a for a, w, h in self.log if w == what and h.startswith(how)]

    @property
    def latched(self) -> bool:
        return LATCH in self.r.gw.latches.active(self.r.gw.ny_date())

    def paged(self, code: str) -> int:
        return self.r.pages.count(code)


# ---- DB-2: the start -------------------------------------------------------------------------------------------
def test_db2_a_trade_is_closed_from_45_s_after_the_last_good_renewal_began(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.sells_fill = True
    s.lose()
    s.run(44)
    assert s.log == [] and s.stop_rests()
    s.run(60)
    assert s.t.state == "closed" and s.working("stop") == []
    assert 45 <= s.sent("cancel", "stop")[0] <= 52


def test_db2_a_good_renewal_before_the_stops_cancel_closes_nothing(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.run(44)
    s.store.down = False
    s.run_for(20)
    assert s.log == [] and s.stop_rests() and not s.latched and s.r.gw.armed()


def test_db2_a_good_renewal_after_the_start_with_the_stop_not_touched_yet_closes_nothing(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.r.quotes.q.pop(OCC)  # no price, so no close yet (DB-4)
    s.run(52)
    assert s.latched and s.log == []
    s.store.down = False
    s.poll()
    s.r.quotes.set(OCC, "1.95", "2.05")
    s.run_for(20)
    assert s.log == [] and s.stop_rests()


def test_db2_two_failed_renewals_are_not_enough_however_long_ago_the_last_good_one(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.r.clock.t += dt.timedelta(seconds=46)  # a poll that was held up elsewhere
    s.poll()
    s.poll()
    assert s.log == [] and not s.latched
    s.poll()
    assert s.latched and s.sent("cancel", "stop")


def test_db2_a_renewal_that_another_holder_took_starts_no_close(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.run(30)
    s.store.down = False
    s.store.rows["live-main"] = ["execution.other", 9, s.r.clock() + dt.timedelta(hours=1)]
    s.run_for(150)
    assert s.log == [] and s.stop_rests() and not s.latched


@pytest.mark.parametrize("back", [44.0, 46.0])
def test_db2_the_database_back_a_second_either_side_of_the_start(tmp_path: Path, back: float) -> None:
    s = Sim(tmp_path)
    s.store.fail_s = 0.0  # a database that refuses at once: polls land close to the second
    s.lose()
    while s.age < back - 1.2:
        s.poll()
    if back > 45:
        s.poll_until(lambda: s.latched)
    s.store.down = False
    s.run_for(40)
    assert s.stop_rests() and s.latched is (back > 45)


def test_db2_a_database_up_and_down_every_few_seconds_closes_nothing_and_latches_nothing(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    for i in range(60):
        s.store.down = i % 4 != 0
        s.poll()
    assert s.log == [] and s.stop_rests() and not s.latched and s.r.gw.armed()


# ---- DB-3: the cut-off and the way back ------------------------------------------------------------------------
@pytest.mark.parametrize("call_s", [0.2, 2.0, 5.0, 10.0])
@pytest.mark.parametrize("lots", [1, 2])
def test_db3_an_unsold_trade_is_back_under_its_stop_with_20_s_to_spare(
    tmp_path: Path, call_s: float, lots: int
) -> None:
    s = Sim(tmp_path, lots=lots, call_s=call_s)
    s.lose()
    s.run(WINDOW_S + 60)
    assert s.stop_rests(lots)
    if s.sent("cancel", "stop"):
        assert call_s < 5 and s.sent("place", "stop")[-1] + call_s <= WINDOW_S - 20  # accepted, then read back
    else:
        assert call_s >= 5  # no time to undo a close: the stop was never touched
    assert all(a < 70 for a in s.sent("cancel", "stop") + s.sent("place", "limit"))
    assert all(a < WINDOW_S for a, _, _ in s.log)
    assert s.paged("DATABASE_LOST_STOP_KEPT") == 1 and s.paged("DATABASE_LOST_NO_STOP") == 0


@pytest.mark.parametrize("slow_from", [46, 47, 48, 50, 52, 55, 58, 60, 62, 64, 66, 68, 69, 70])
@pytest.mark.parametrize("slow_s", [2.0, 5.0, 10.0])
def test_db3_a_broker_that_turns_slow_during_the_close_ends_with_the_stop_or_with_a_page(
    tmp_path: Path, slow_from: int, slow_s: float
) -> None:
    s = Sim(tmp_path)
    s.call_s = lambda age, _name: slow_s if age >= slow_from else 0.2
    s.lose()
    s.run(WINDOW_S + 60)
    assert s.latched
    assert all(a <= WINDOW_S + slow_s for a, _, _ in s.log)  # started inside the window; it lands when it lands
    assert not (s.working("stop") and s.working("limit"))
    assert s.stop_rests() or s.paged("DATABASE_LOST_NO_STOP") == 1
    if slow_s <= 5 or slow_from <= 64:  # the cut-off comes earlier for a slower broker, also with the sell out
        assert s.stop_rests()
    if slow_from <= 56:
        assert max(s.sent("place", "stop"), default=0.0) <= 100.5


def test_db3_a_sell_that_fills_while_it_is_taken_back_closes_the_trade_and_no_stop_is_sent(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    real = s.r.b.cancel

    def cancel(oid: str, *, protective: bool = True) -> None:
        rec = s.r.b.orders[oid]
        if rec.type == "limit" and s.age >= 69:
            s.r.b.fill(oid, str(rec.limit))  # the fill is there before the cancel
        real(oid, protective=protective)

    s.r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    s.run(68)
    stops = len(s.sent("place", "stop"))
    s.run(WINDOW_S + 20)
    assert s.t.state == "closed" and s.t.exit_reason == CODE
    assert s.working("stop") == [] and len(s.sent("place", "stop")) == stops
    assert s.paged("DATABASE_LOST_NO_STOP") == 0


@pytest.mark.parametrize("fills_at", [47, 69])  # while the sell works, and as it is taken back
def test_db3_a_part_fill_leaves_the_rest_under_a_stop_of_its_size(tmp_path: Path, fills_at: float) -> None:
    s = Sim(tmp_path, lots=2)
    s.lose()
    real = s.r.b.cancel

    def cancel(oid: str, *, protective: bool = True) -> None:
        rec = s.r.b.orders[oid]
        if rec.type == "limit" and s.age >= fills_at == 69:
            s.r.b.fill(oid, str(rec.limit), 1)
        real(oid, protective=protective)

    s.r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    if fills_at < 69:
        s.run(46)
        s.poll_until(lambda: bool(s.working("limit")))
        x = s.working("limit")[0]
        s.r.b.fill(x.id, str(x.limit), 1)
    s.run(WINDOW_S + 20)
    assert s.t.held == 1 and s.stop_rests(1)
    assert all(h == "stop 1" for at, w, h in s.log if w == "place" and at > s.sent("cancel", "limit")[-1])


def test_db3_a_sell_whose_cancel_is_never_confirmed_has_no_stop_beside_it_and_is_paged(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.run(46)
    s.poll_until(lambda: bool(s.working("limit")))
    s.land_s = 1000.0  # the broker takes the cancel and never carries it out
    stops = len(s.sent("place", "stop"))
    sells = len(s.sent("place", "limit"))
    s.run(WINDOW_S + 40)
    assert len(s.sent("place", "stop")) == stops and len(s.sent("place", "limit")) == sells
    assert s.working("limit") and not s.working("stop")
    assert s.paged("DATABASE_LOST_NO_STOP") == 1
    assert max(a for a, _, _ in s.log) < WINDOW_S


@pytest.mark.parametrize("land_s", [1.6, 8.0])  # in the same poll, and after it
def test_db3_a_stop_whose_cancel_lands_late_is_put_back_and_nothing_is_sold(tmp_path: Path, land_s: float) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.r.quotes.q.pop(OCC)
    s.land_s = land_s  # asked before the cut-off, landed after it
    s.at = [(64.0, lambda: s.r.quotes.set(OCC, "1.95", "2.05"))]
    s.run(WINDOW_S + 20)
    assert 64 <= s.sent("cancel", "stop")[0] < 70 and s.sent("place", "limit") == []
    assert s.latched and s.stop_rests() and s.sent("place", "stop")[-1] <= WINDOW_S - 20
    assert s.sent("place", "stop")[-1] - s.sent("cancel", "stop")[0] < land_s + 6  # as soon as the cancel is seen
    assert [n[1] for n in s.t.notes].count("EXIT_DEFERRED_DATABASE_LOST") == (land_s < 2)  # why nothing was sold
    assert not any("FLATTEN_FAILED" in x for x in s.r.pages)


@pytest.mark.parametrize("what", ["kill 3", "the engine's exit", "the engine's flatten"])
@pytest.mark.parametrize("at", [44, 50, 64, 69, 71, 80, 100, 115])
def test_db3_kill_3_and_the_engines_exit_in_the_same_seconds_obey_the_cut_off(
    tmp_path: Path, what: str, at: int
) -> None:
    s = Sim(tmp_path)
    s.lose()

    def act() -> None:
        if what == "kill 3":
            s.r.kill(3, "options_clone")
            return
        kind = "exit" if what.endswith("exit") else "flatten"
        limit = 1.9 if kind == "exit" else None
        s.r.submit(
            s.r.intent(kind, engine="options_clone", option=True, qty=1, limit=limit, stop=None, reason="TARGET")
        )

    s.at = [(float(at), act)]
    s.run(WINDOW_S + 40)
    assert s.stop_rests()
    assert all(a < 70 for a in s.sent("cancel", "stop") + s.sent("place", "limit"))
    assert s.sent("place", "stop")[-1] <= WINDOW_S - 20
    assert not any(p.startswith("FLATTEN_FAILED") for p in s.r.pages)


def test_db3_kill_3_sells_during_the_outage_before_the_cut_off(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.sells_fill = True
    s.lose()
    s.r.kill(3, "options_clone")
    s.run(20)
    assert s.t.state == "closed" and s.t.exit_reason == "KILL_3"


@pytest.mark.parametrize("back", [69.0, 71.0])
def test_db3_the_database_back_a_second_either_side_of_the_cut_off(tmp_path: Path, back: float) -> None:
    s = Sim(tmp_path)
    s.store.fail_s = 0.0
    s.lose()
    s.run(back)
    s.store.down = False
    s.run_for(60)
    assert s.stop_rests() and s.latched and not s.r.gw.armed()
    s.r.b.fill(s.t.stop_broker_id, "1.50")
    s.poll()
    assert s.t.state == "closed" and s.t.exit_reason != CODE  # the close that did not happen


def test_db3_after_the_database_is_back_kill_3_sells_again(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.run(90)
    s.store.down = False
    s.poll()
    s.sells_fill = True
    s.r.kill(3, "options_clone")
    s.run_for(20)
    assert s.t.state == "closed" and s.t.exit_reason == "KILL_3"


@pytest.mark.parametrize("kind", ["exit", "flatten"])
@pytest.mark.parametrize("posts_again", [False, True])
@pytest.mark.parametrize("restarts", [False, True])
def test_db3_an_exit_held_by_the_cut_off_is_carried_out_once_when_the_database_is_back(
    tmp_path: Path, kind: str, posts_again: bool, restarts: bool
) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.run(90)
    asked = s.r.intent(kind, engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
    res = s.r.submit(asked)
    assert res.status == "accepted" and res.detail["held"] == "EXIT_DEFERRED_DATABASE_LOST"
    assert s.r.submit(asked).detail["held"] == "EXIT_DEFERRED_DATABASE_LOST"  # and the same when asked again
    s.sells_fill = True
    before = len(s.sent("place", "limit"))
    if restarts:
        s.r.restart()
        s.t = s.r.oms.trades[s.t.trade_id]
    s.store.down = False
    for _ in range(4):
        if posts_again:
            s.r.submit(asked)
        s.poll()
    assert s.t.state == "closed" and s.t.exit_reason == "TARGET"
    assert len(s.sent("place", "limit")) == before + 1
    assert s.r.submit(asked).status == "duplicate"


@pytest.mark.parametrize("kind", ["exit", "flatten"])
@pytest.mark.parametrize("posts_again", [False, True])
@pytest.mark.parametrize("restarts", [False, True])
def test_db3_an_exit_held_by_the_cut_off_outlives_the_lease_s_window_and_is_carried_out_once(
    tmp_path: Path, kind: str, posts_again: bool, restarts: bool
) -> None:
    """The outage outlasts the 110 s: a post in between is refused, and what was asked at 90 s still stands."""
    s = Sim(tmp_path)
    s.lose()
    s.run(90)
    asked = s.r.intent(kind, engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
    assert s.r.submit(asked).detail["held"] == "EXIT_DEFERRED_DATABASE_LOST"
    s.run(130)
    if posts_again:
        res = s.r.submit(asked)
        assert res.status == "refused" and res.codes == ["LEASE_NOT_HELD"]
    if restarts:
        s.r.holder = "execution.serve2"
        s.r.restart()
        s.t = s.r.oms.trades[s.t.trade_id]
    s.sells_fill = True
    before = len(s.sent("place", "limit"))
    s.store.down = False
    s.run_for(40)
    assert s.t.state == "closed" and s.t.exit_reason == "TARGET"
    assert len(s.sent("place", "limit")) == before + 1


@pytest.mark.parametrize("at", [55.0, 72.0, 90.0])
def test_db3_an_engine_that_raises_its_stop_too_late_to_undo_it_leaves_the_old_one_resting(
    tmp_path: Path, at: float
) -> None:
    """A raise is a cancel and a new stop. Asked at 55 s with calls of 2 s, it has made its reads at 67 s, and the
    three calls that follow the cancel do not end before the cut-off."""
    s = Sim(tmp_path, call_s=2.0)
    s.r.quotes.q.pop(OCC)  # the close itself waits (DB-4)
    s.lose()
    raised = s.r.intent("protect", engine="options_clone", option=True, qty=1, limit=2.0, stop=1.7, reason="TRAIL")
    got: list[Any] = []

    def ask() -> None:
        s.r.clock.t += dt.timedelta(seconds=max(0.0, at - s.age))
        got.append(s.r.submit(raised))

    s.at = [(at - 12, ask)]
    s.run(WINDOW_S + 20)
    assert got[0].codes == ["STOP_MOVE_DEFERRED"]
    assert s.log == [] and s.stop_rests() and str(s.working("stop")[0].stop) == "1.50"
    s.r.quotes.set(OCC, "1.95", "2.05")
    s.store.down = False
    s.run_for(60)
    assert s.stop_rests() and str(s.working("stop")[0].stop) == "1.70"  # the promise is kept afterwards


@pytest.mark.parametrize("kind", ["exit", "flatten"])
def test_db3_the_last_guard_no_sell_is_sent_past_the_cut_off_by_any_path(tmp_path: Path, kind: str) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.run(80)
    legs, sent = dict(s.r.sender.ob.legs), len(s.log)
    req = next(x.request for x in legs.values() if x.kind == "flatten")  # the sell that was taken back
    with pytest.raises(LeaseError):
        s.r.sender.send(kind, s.t.trade_id, s.t.engine, req, entry=False)
    assert dict(s.r.sender.ob.legs) == legs and len(s.log) == sent


def test_db3_an_exit_held_by_the_cut_off_waits_for_a_price_and_ends_with_its_trade(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.run(80)
    s.r.quotes.q.pop(OCC)
    asked = s.r.intent("flatten", engine="options_clone", option=True, qty=1, limit=None, stop=None, reason="TARGET")
    s.r.submit(asked)
    s.store.down = False
    s.run_for(10)
    assert s.t.state == "open" and s.stop_rests()
    sells = len(s.sent("place", "limit"))
    s.r.b.fill(s.t.stop_broker_id, "1.50")
    s.r.quotes.set(OCC, "1.40", "1.50")
    s.run_for(20)
    assert s.t.state == "closed" and len(s.sent("place", "limit")) == sells


def test_db3_kill_3_set_between_the_cut_off_and_the_windows_end_sells_once_the_database_is_back(
    tmp_path: Path,
) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.run(104)
    asked = s.r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
    s.r.submit(asked)
    s.r.kill(3, "options_clone")
    s.poll()
    before = len(s.sent("place", "limit"))
    assert s.stop_rests()
    s.sells_fill = True
    s.store.down = False
    s.run_for(12)
    assert s.t.state == "closed" and s.t.exit_reason == "KILL_3"
    assert len(s.sent("place", "limit")) == before + 1


def test_db3_two_trades_leave_room_to_put_back_both(tmp_path: Path) -> None:
    s = Sim(tmp_path, call_s=2.0)
    s.lose()
    assert s.r.gw.database_lost.cut_off_s() == pytest.approx(70)  # five calls of 2 s for one: the latest time holds
    s.store.down = False
    s.r.entered(symbol="ABC")
    s.lose()
    assert s.r.gw.database_lost.cut_off_s() == pytest.approx(65)  # and five more for the other
    s.run(WINDOW_S + 20)
    assert s.latched and s.stop_rests() and s.sent("place", "limit")
    assert len(s.r.b.resting_stops("ABC")) == 1 and not [x for x in s.r.b.working("ABC") if x.type == "limit"]
    assert max(s.sent("place", "stop")) <= WINDOW_S - 20


@pytest.mark.parametrize("lands_s", [0.0, 60.0])  # the sell's cancel: at once, or only when our window is over
def test_db3_a_second_gateway_gets_the_lease_only_after_our_last_send_and_we_send_nothing_after(
    tmp_path: Path, lands_s: float
) -> None:
    s = Sim(tmp_path)
    other_store = MemoryLeaseStore(s.r.clock)
    other_store.rows = s.store.rows  # the same table; only our own way to it is gone
    other = Lease(other_store, "live-main", "execution.other", monotonic=lambda: s.r.clock().timestamp())
    s.lose()
    s.r.kill(3, "options_clone")
    s.at = [(68.0, lambda: setattr(s, "land_s", lands_s))]
    taken: float | None = None
    while s.age < 200:
        s.poll()
        if taken is None and other.acquire():
            taken = s.age
    assert taken is not None and taken >= 119 and s.sent("cancel", "limit")[-1] > 69
    assert s.stop_rests() is (lands_s == 0) and s.paged("DATABASE_LOST_NO_STOP") == (lands_s > 0)
    assert max(a for a, _, _ in s.log) < WINDOW_S
    s.store.down = False  # we can read the table again: it names the other
    before = len(s.log)
    for _ in range(60):
        assert other.acquire()
        s.poll()
    assert len(s.log) == before and other.token == 2


def test_db3_a_partial_exit_is_not_started_once_the_whole_trade_is_being_closed(tmp_path: Path) -> None:
    s = Sim(tmp_path, lots=2, call_s=0.05)  # so fast that there would be time for the part
    s.store.fail_s = 0.0
    s.lose()
    s.r.quotes.q.pop(OCC)  # so that the close itself waits (DB-4); the part has a price of its own
    part = s.r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
    s.at = [(46.0, lambda: s.r.submit(part))]
    s.run(WINDOW_S + 20)
    assert s.log == [] and s.stop_rests(2)


@pytest.mark.parametrize(("age_s", "misses", "sold"), [(44.0, 3, True), (46.0, 2, True), (46.0, 3, False)])
def test_db3_a_partial_exit_is_held_from_the_moment_the_whole_trade_is_being_closed(
    tmp_path: Path, age_s: float, misses: int, sold: bool
) -> None:
    s = Sim(tmp_path, lots=2, call_s=0.05)  # so fast that all of its way back still fits
    s.store.fail_s = 0.0
    s.lose()
    s.r.quotes.q.pop(OCC)
    for _ in range(misses):
        s.poll()
    s.r.clock.t += dt.timedelta(seconds=age_s - s.age)
    s.r.submit(s.r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET"))
    assert bool(s.sent("place", "limit")) is sold


# ---- DB-4: no price, no cancel ---------------------------------------------------------------------------------
@pytest.mark.parametrize("quote", ["none", "old", "no bid", "halted", "halt unknown"])
def test_db4_without_a_fresh_quote_the_stop_is_left_alone(tmp_path: Path, quote: str) -> None:
    s = Sim(tmp_path)
    q = s.r.quotes
    if quote == "none":
        q.q.pop(OCC)
    else:
        age, bid = (6.0 if quote == "old" else 0.1), ("0" if quote == "no bid" else "1.95")
        state = {"halted": "halted", "halt unknown": "unknown"}.get(quote)
        q.set(OCC, bid, "2.05", age_s=age, halt_state=state)
    s.lose()
    s.run(WINDOW_S + 20)
    assert s.log == [] and s.stop_rests()
    assert s.latched and s.paged("DATABASE_LOST_STOP_KEPT") == 1


def test_db4_a_quote_that_comes_back_before_the_cut_off_is_used(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.sells_fill = True
    s.r.quotes.q.pop(OCC)
    s.lose()
    s.at = [(55.0, lambda: s.r.quotes.set(OCC, "1.95", "2.05"))]
    s.run(75)
    assert s.t.state == "closed" and s.sent("cancel", "stop")[0] >= 55


def test_db4_an_old_unknown_halt_never_sells_on_the_brokers_mark_without_a_quote(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.r.quotes.q.pop(OCC)
    s.t.halt_unknown_since = (s.r.clock() - dt.timedelta(minutes=30)).isoformat()
    s.lose()
    s.run(WINDOW_S + 20)
    assert s.latched and s.log == [] and s.stop_rests()


# ---- DB-5: the latch -------------------------------------------------------------------------------------------
def test_db5_an_outage_of_45_s_latches_until_the_owner_clears_it_and_no_entry_is_taken(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.sells_fill = True
    s.lose()
    s.run(60)
    s.store.down = False
    s.run_for(20)
    assert s.latched and not s.r.gw.armed() and "LATCH" in s.r.gw.disarmed
    assert s.paged("LATCH_DATABASE_LOST") == 1
    s.r.clock.t += dt.timedelta(minutes=1)
    s.r.arm()  # a new arming is refused while the file stands
    assert not s.r.gw.armed() and "LATCHED" in s.r.gw.arm_refused
    res = s.r.submit(s.r.intent(symbol="XYZ"))
    assert res.status == "refused" and "LATCH_DATABASE_LOST" in res.codes
    s.r.restart()
    assert s.latched


def test_db5_with_no_trade_open_an_armed_gateway_latches_too_and_a_shorter_outage_does_not(tmp_path: Path) -> None:
    s = Sim(tmp_path, trade=False)
    s.lose()
    s.run(44)
    assert not s.latched and s.r.gw.armed()
    s.run(52)
    assert s.latched and not s.r.gw.armed() and s.log == []


def test_db5_neither_armed_nor_holding_nothing_is_latched(tmp_path: Path) -> None:
    s = Sim(tmp_path, trade=False)
    s.r.arm_record = None
    s.r.gw.poll()
    assert not s.r.gw.armed()
    s.lose()
    s.run(130)
    assert not s.latched


def test_db5_a_trade_open_with_nothing_armed_is_closed_and_latched(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.sells_fill = True
    s.r.arm_record = None
    s.r.gw.poll()
    s.lose()
    s.run(60)
    assert s.t.state == "closed" and s.latched


def test_db5_a_latch_removed_during_the_outage_is_back_at_the_next_poll(tmp_path: Path) -> None:
    s = Sim(tmp_path, trade=False)
    s.lose()
    s.run(52)
    (s.r.data / "latches" / LATCH).unlink()
    s.poll()
    assert s.latched


def test_db5_a_restart_in_the_middle_keeps_the_latch_and_sends_nothing(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.run(46)
    s.poll_until(lambda: bool(s.working("limit")))
    s.r.holder = "execution.serve2"  # a new process has a new holder id
    s.r.restart()
    before = len(s.log)
    s.r.beat()
    for _ in range(10):
        s.poll()
    assert s.latched and len(s.log) == before  # it holds no lease: it may send nothing (a named limit)
    s.store.down = False
    s.run_for(130)  # the old row runs out, the new process takes the lease and puts the trade in order
    s.run_for(20)
    assert s.latched and s.stop_rests() and not s.r.gw.armed()


@pytest.mark.parametrize("trade", [True, False])
@pytest.mark.parametrize("before", [20.0, 40.0])
def test_db5_a_process_started_in_the_outage_counts_it_from_its_own_start(
    tmp_path: Path, trade: bool, before: float
) -> None:
    s = Sim(tmp_path, trade=trade)
    s.lose()
    s.run(before)
    s.r.holder = "execution.serve2"
    s.r.restart()
    s.run_for(40)
    assert not s.latched  # it knows of no outage before its own start
    s.run_for(12)
    assert s.latched and s.paged("LATCH_DATABASE_LOST") == 1
    s.run_for(60)
    s.store.down = False
    s.run_for(180)
    assert s.r.lease.held() and not s.r.gw.armed() and "LATCHED" in s.r.gw.arm_refused
    assert s.log == [] and (not trade or s.stop_rests())  # it held no lease: it sold nothing


def test_db5_a_process_started_in_a_short_outage_or_with_nothing_to_arm_latches_nothing(tmp_path: Path) -> None:
    s = Sim(tmp_path / "short")
    s.lose()
    s.r.restart()
    s.run_for(40)
    s.store.down = False
    s.run_for(150)
    assert not s.latched and s.r.gw.armed()
    s = Sim(tmp_path / "off", trade=False)
    s.r.arm_record = None
    s.r.gw.poll()
    s.lose()
    s.r.restart()
    s.run_for(100)
    assert not s.latched


def test_db5_a_process_refused_by_another_holder_counts_from_its_last_answer(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.store.rows["live-main"] = ["execution.other", 9, s.r.clock() + dt.timedelta(minutes=2)]
    s.r.holder = "execution.serve2"
    s.r.restart()
    s.run_for(60)
    s.store.down = True
    s.run_for(40)
    assert not s.latched
    s.run_for(12)
    assert s.latched


def test_db5_a_full_disk_at_the_same_time_leaves_a_stop_and_no_arming(tmp_path: Path, monkeypatch: Any) -> None:
    from quantdesk_execution.oms.trades import TradeStore
    from quantdesk_execution.risk.latches import Latches

    s = Sim(tmp_path)
    s.lose()
    full = {"on": False}
    save, trip = TradeStore.save, Latches.trip

    def no_space(real: Any) -> Any:
        def f(*a: Any, **k: Any) -> Any:
            if full["on"]:
                raise OSError(28, "No space left on device")
            return real(*a, **k)

        return f

    monkeypatch.setattr(TradeStore, "save", no_space(save))
    monkeypatch.setattr(Latches, "trip", no_space(trip))
    s.at = [(40.0, lambda: full.update(on=True))]
    s.run(WINDOW_S + 20)
    assert s.stop_rests() and not s.r.gw.armed()
    assert s.paged("LATCH_DATABASE_LOST") == 1 and s.paged("LATCH_UNREADABLE") == 1
    s.store.down = False
    s.r.clock.t += dt.timedelta(minutes=1)
    s.r.arm()  # the latch could not be written: the arming is refused all the same
    assert not s.r.gw.armed() and "LATCHED" in s.r.gw.arm_refused
    full["on"] = False
    s.poll()
    assert s.latched


@pytest.mark.parametrize("full_from", [46.0, 48.0, 50.0, 55.0, 60.0, 68.0, 70.0])
def test_db5_a_disk_that_fills_during_the_close_never_leaves_the_trade_without_its_stop(
    tmp_path: Path, monkeypatch: Any, full_from: float
) -> None:
    from quantdesk_execution.oms.trades import TradeStore

    s = Sim(tmp_path)
    s.lose()
    save = TradeStore.save

    def f(*a: Any, **k: Any) -> Any:
        if s.age >= full_from:
            raise OSError(28, "No space left on device")
        return save(*a, **k)

    monkeypatch.setattr(TradeStore, "save", f)
    s.run(WINDOW_S)
    assert s.latched and s.stop_rests()


# ---- DB-6: what the owner and the record see -------------------------------------------------------------------
def test_db6_the_close_carries_its_own_reason_and_no_other_page_speaks_for_it(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.sells_fill = True
    s.lose()
    before = len(s.r.pages)
    s.run(WINDOW_S + 20)
    assert s.t.exit_reason == CODE and [n[1:3] for n in s.t.notes if n[1] == "CLOSED"] == [["CLOSED", CODE]]
    assert set(s.r.pages[before:]) == {
        *("LEASE_LOST", "LATCH_DATABASE_LOST", "DISARMED_LATCH", "DATABASE_LOST_SOLD", "DATABASE_LOST_SOLD_T1")
    }


def test_db6_an_unsold_trade_is_paged_once_and_never_as_a_failed_flatten(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    before = len(s.r.pages)
    s.run(WINDOW_S + 60)
    new = [p for p in s.r.pages[before:] if not p.endswith("_T1")]
    assert sorted(new) == ["DATABASE_LOST_STOP_KEPT", "DISARMED_LATCH", "LATCH_DATABASE_LOST", "LEASE_LOST"]


# ---- the broker's part ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("what", ["stop", "sell"])
def test_db3_a_rate_limited_broker_in_the_same_minute_never_leaves_the_trade_bare_in_silence(
    tmp_path: Path, what: str
) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.run(46)
    s.poll_until(lambda: bool(s.working("limit")))
    real = s.r.b.place
    left = [1]

    def place(req: Any) -> Any:
        if req.type == ("stop" if what == "stop" else "limit") and left[0]:
            left[0] -= 1
            raise TransportError("HTTP 429")
        return real(req)

    s.r.b.place = place  # type: ignore[method-assign]
    s.run(WINDOW_S + 20)
    # a send answered 429 is unknown until the resolver has settled it: about 30 s for a stop, 120 s for a sell. No
    # stop is put beside a sell that may be there (a named limit)
    assert left == [0] and s.latched
    assert s.stop_rests() if what == "stop" else s.paged("DATABASE_LOST_NO_STOP") == 1
    assert max(a for a, _, _ in s.log) < WINDOW_S


@pytest.mark.parametrize("refused_s", [6.0, 10.0, 25.0])
@pytest.mark.parametrize("before", [0, 3])  # tries the trade had used up before the outage
def test_db3_a_stop_the_broker_refuses_after_the_cut_off_is_tried_every_poll_and_never_given_up(
    tmp_path: Path, refused_s: float, before: int
) -> None:
    s = Sim(tmp_path)
    s.t.rerests = before
    s.lose()
    real, first, polls = s.r.b.place, [], []

    def place(req: Any) -> Any:
        if req.type == "stop" and s.age >= 70:
            first.append(s.age)
            polls.append(s.r.gw.database_lost._failed)
            if s.age < first[0] + refused_s:
                raise BrokerRejected(422, "refused")
        return real(req)

    s.r.b.place = place  # type: ignore[method-assign]
    s.run(WINDOW_S + 20)
    assert s.stop_rests() and first[-1] <= first[0] + refused_s + 5.5  # a poll later
    assert len(set(polls)) == len(polls) > 1  # once a poll
    assert not s.t.protect_given_up and s.t.rerests == before
    assert not [p for p in s.r.pages if "PROTECT_FAILED_CLOSING" in p]


def test_db3_a_stop_given_up_during_the_outage_is_tried_again_from_the_cut_off_on(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.r.quotes.q.pop(OCC)  # so that the rule itself sells nothing
    s.lose()
    real = s.r.b.place

    def place(req: Any) -> Any:
        if req.type == "stop" and s.age < 75:
            raise BrokerRejected(422, "refused")
        return real(req)

    s.r.b.place = place  # type: ignore[method-assign]
    s.at = [(30.0, lambda: s.r.b._cancel_now(s.r.b.orders[s.t.stop_broker_id]))]  # the broker ends the stop
    s.run(66)
    assert s.t.protect_given_up
    s.run(WINDOW_S)
    assert s.stop_rests() and 75 <= s.sent("place", "stop")[-1] <= 80


@pytest.mark.parametrize("call_s", [0.2, 1.0, 1.5, 2.0, 3.0])
def test_db3_a_partial_exit_goes_only_with_time_for_the_whole_stop_to_come_back(tmp_path: Path, call_s: float) -> None:
    """An unfilled part leaves a stop for the rest only, and making that whole is a cancel and a new stop too."""
    seen = set()
    for at in range(2, 45, 3):
        s = Sim(tmp_path / str(at), lots=2, call_s=call_s)
        s.r.quotes.q.pop(OCC)  # the rule itself waits (DB-4): what is sent is the part's alone
        s.lose()
        s.run(at)
        part = s.r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
        res = s.r.submit(part)
        held = res.detail.get("held")
        seen.add(held)
        assert held in (None, "EXIT_DEFERRED_DATABASE_LOST")
        s.run(WINDOW_S + 20)
        assert s.stop_rests(2), (at, s.log)
        assert not held or s.sent("place", "limit") == [], (at, s.log)
    assert "EXIT_DEFERRED_DATABASE_LOST" in seen and (call_s > 1.5 or None in seen)


def test_db3_a_partial_exit_with_no_time_for_its_resize_leaves_the_full_stop_untouched(tmp_path: Path) -> None:
    s = Sim(tmp_path, lots=2, call_s=2.0)
    s.lose()
    s.run(18)
    s.r.quotes.q.pop(OCC)
    part = s.r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
    assert s.r.submit(part).detail["held"] == "EXIT_DEFERRED_DATABASE_LOST"
    s.run(WINDOW_S + 20)
    assert s.log == [] and s.stop_rests(2)


def entering(tmp_path: Path, *, call_s: float, lots: int = 2, ttl: int = 120) -> Sim:
    """An armed gateway whose only trade is an entry that works at the broker, unfilled, when the store is lost."""
    s = Sim(tmp_path, trade=False)
    s.r.quotes.set(OCC, "1.95", "2.05")
    doc = s.r.intent(engine="options_clone", option=True, qty=lots, limit=2.0, stop=1.5, max_loss=500, ttl=ttl)
    s.lose()
    s.store.down = False
    assert s.r.submit(doc).status == "accepted"
    s.t = s.r.trade(doc)
    s.call_s = lambda _age, _name: call_s
    s.lose()
    return s


@pytest.mark.parametrize("call_s", [0.2, 2.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0])
def test_db3_an_entry_that_still_works_is_cancelled_before_the_window_ends_however_slow_the_broker(
    tmp_path: Path, call_s: float
) -> None:
    s = entering(tmp_path, call_s=call_s)
    s.at = [(112.0, lambda: s.r.b.fill(s.t.entry_cid, "2.00") if s.r.b.working(OCC) else None)]
    s.run(WINDOW_S + 40)
    assert s.sent("cancel", "limit") and s.sent("cancel", "limit")[0] < WINDOW_S
    assert s.r.b.held_qty(OCC) == 0 and s.t.state == "aborted"


@pytest.mark.parametrize("fills", [1, 2])
def test_db3_an_entry_that_fills_while_it_is_cancelled_past_the_cut_off_gets_its_stop_at_once(
    tmp_path: Path, fills: int
) -> None:
    s = entering(tmp_path, call_s=5.0)
    real = s.r.b.cancel

    def cancel(oid: str, *, protective: bool = True) -> None:
        if s.r.b.orders[oid].type == "limit" and s.r.b.held_qty(OCC) == 0:
            s.r.b.fill(oid, "2.00", fills)  # the fill is there before the cancel
        real(oid, protective=protective)

    s.r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    s.run(WINDOW_S + 40)
    assert s.sent("cancel", "limit")[0] >= 60 and s.stop_rests(fills)  # past the cut-off of a broker of 5 s
    assert s.sent("place", "stop")[-1] <= WINDOW_S - 20 and s.sent("place", "limit") == []


@pytest.mark.parametrize("fails", ["cancel", "get", "position"])
def test_db3_a_fault_while_an_entry_is_ended_never_stops_the_poll(tmp_path: Path, fails: str) -> None:
    s = entering(tmp_path, call_s=0.2)
    polls: list[float] = []
    real, wrong = getattr(s.r.b, fails), [True]

    def call(*a: Any, **k: Any) -> Any:
        if wrong[0] and 45 <= s.age < 80:
            raise RuntimeError("not an answer")
        return real(*a, **k)

    setattr(s.r.b, fails, call)
    reconcile = s.r.gw._reconcile

    def last_step() -> None:
        polls.append(s.age)
        reconcile()

    s.r.gw._reconcile = last_step  # type: ignore[method-assign]
    s.run(WINDOW_S + 20)
    assert len([a for a in polls if 45 <= a < 80]) > 5  # the poll went on to its end every time
    assert s.r.b.held_qty(OCC) == 0 and not s.r.b.working(OCC) and s.latched


def test_db3_an_entrys_cancel_that_was_not_taken_is_asked_again_at_every_poll_of_the_window(tmp_path: Path) -> None:
    s = entering(tmp_path, call_s=0.2)
    real, asked = s.r.b.cancel, []

    def cancel(oid: str, *, protective: bool = True) -> None:
        asked.append(s.age)
        if s.age < 100:
            raise BrokerRejected(429, "later")
        real(oid, protective=protective)

    s.r.b.cancel = cancel  # type: ignore[method-assign,assignment]
    s.run(WINDOW_S + 40)
    assert len(asked) > 10 and max(b - a for a, b in itertools.pairwise(asked)) < 9
    assert s.t.state == "aborted" and s.r.b.held_qty(OCC) == 0


def one_slow_call(s: Sim, call_s: float) -> None:
    """A single broker call of `call_s` in the last two minutes: the cut-off computed from it is 35 s and less."""
    s.r.gw.database_lost.took(call_s)


def test_db3_one_missed_renewal_beside_one_slow_broker_call_holds_no_exit(tmp_path: Path) -> None:
    s = Sim(tmp_path, lots=2)
    s.lose()
    s.poll()
    one_slow_call(s, 18.0)  # so slow that no time at all is left by it
    assert s.r.gw.database_lost.cut_off_s() < s.age
    s.sells_fill = True
    asked = s.r.intent("exit", engine="options_clone", option=True, qty=2, limit=1.9, stop=None, reason="TARGET")
    res = s.r.submit(asked)
    assert res.status == "accepted" and "held" not in res.detail
    assert s.t.state == "closed" and s.t.exit_reason == "TARGET"


def test_db3_one_missed_renewal_beside_one_slow_broker_call_takes_no_sell_back(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.store.down = False
    s.r.submit(s.r.intent("flatten", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET"))
    assert s.working("limit") and not s.working("stop")
    s.store.down = True
    one_slow_call(s, 18.0)
    s.poll()  # the renewal that is missed
    assert s.sent("cancel", "limit") == [] and s.working("limit")  # it keeps its own time, as without the outage


@pytest.mark.parametrize("what", ["kill", "flatten"])
@pytest.mark.parametrize("call_s", [5.0, 7.0])
def test_db3_polls_that_a_slow_broker_makes_long_do_not_put_the_cut_off_off(
    tmp_path: Path, call_s: float, what: str
) -> None:
    """Three renewals can take 80 s to fail then: the cut-off counts from 45 s at the latest."""
    for at in (0, 12, 24, 36, 48, 54):
        s = Sim(tmp_path / f"{at}", call_s=call_s)
        s.lose()
        doc = s.r.intent("flatten", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
        s.at = [(at, (lambda s=s: s.r.kill(3)) if what == "kill" else (lambda s=s, doc=doc: s.r.submit(doc)))]  # type: ignore[misc]
        s.run(WINDOW_S)
        assert s.stop_rests(), at


@pytest.mark.parametrize("kind", ["exit", "flatten"])
@pytest.mark.parametrize("restarts", [False, True])
@pytest.mark.parametrize("at", [55.0, 62.0, 67.0, 69.5])
def test_db3_an_exit_that_joined_the_rules_sell_and_was_taken_back_with_it_is_held_like_any_other(
    tmp_path: Path, at: float, restarts: bool, kind: str
) -> None:
    s = Sim(tmp_path)
    s.lose()
    asked = s.r.intent(kind, engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
    s.run(at)
    first = s.r.submit(asked)
    assert first.status == "accepted" and first.detail["flat"] is False
    s.run(90)
    assert s.stop_rests() and not s.r.gw._exit_sells(asked["intent_id"])
    assert "EXIT_DEFERRED_DATABASE_LOST" in s.t.held_exits[asked["intent_id"]]["codes"]
    assert s.r.submit(asked).detail["held"] == "EXIT_DEFERRED_DATABASE_LOST"
    s.sells_fill = True
    if restarts:
        s.r.restart()
        s.t = s.r.oms.trades[s.t.trade_id]
    s.store.down = False
    for _ in range(4):
        s.poll()
    assert s.t.state == "closed" and s.t.exit_reason == "TARGET"


def test_db3_an_exit_whose_run_ends_with_the_rules_sell_taken_back_says_so(tmp_path: Path) -> None:
    said = []
    for tenth in range(640, 700, 5):
        s = Sim(tmp_path / f"{tenth}")
        s.lose()
        s.run(tenth / 10)
        res = s.r.submit(
            s.r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
        )
        if s.sent("place", "stop"):  # the sell it followed was taken back before it was answered
            said.append(res.detail.get("held"))
    assert said and set(said) == {"EXIT_DEFERRED_DATABASE_LOST"}


def test_db5_a_trade_the_rule_sold_is_paged_as_sold_and_only_that_one(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.sells_fill = True
    s.lose()
    s.run(80)
    assert s.t.state == "closed" and s.paged("DATABASE_LOST_SOLD_T1") == 1
    assert s.paged("LATCH_DATABASE_LOST") == 1 and s.paged("DATABASE_LOST_NO_TRADE") == 0
    assert not [p for p in s.r.pages if "STOP_KEPT" in p or "NO_STOP" in p]


def test_db5_a_sale_read_only_after_the_database_is_back_is_paged_as_sold(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.poll_until(lambda: bool(s.working("limit")))
    s.r.b.fill(s.t.exit_cids[-1], "1.95")
    s.store.down = False
    s.poll()
    s.poll()
    assert s.t.state == "closed" and s.paged("DATABASE_LOST_SOLD_T1") == 1


def test_db5_a_trade_put_back_and_sold_by_another_later_is_not_paged_as_sold_by_the_rule(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.run(100)
    s.store.down = False
    s.sells_fill = True
    s.r.kill(3)
    for _ in range(5):
        s.poll()
    assert s.t.state == "closed" and s.t.exit_reason == "KILL_3" and s.paged("DATABASE_LOST_SOLD_T1") == 0


def test_db5_with_no_trade_open_the_page_says_so(tmp_path: Path) -> None:
    s = Sim(tmp_path, trade=False)
    s.lose()
    s.run(80)
    assert s.paged("LATCH_DATABASE_LOST") == s.paged("DATABASE_LOST_NO_TRADE") == 1
    assert s.paged("DATABASE_LOST_NOT_LATCHED") == 0


@pytest.mark.parametrize("trade", [False, True])
def test_db5_a_latch_that_could_not_be_written_is_paged_as_such(tmp_path: Path, monkeypatch: Any, trade: bool) -> None:
    from quantdesk_execution.risk.latches import Latches

    def full(*_: Any, **__: Any) -> None:
        raise OSError(28, "No space left on device")

    s = Sim(tmp_path, trade=trade)
    if trade:  # held, and disarmed before the outage: no disarm speaks for the latch
        s.r.arm_record = None
        s.poll()
        assert not s.r.gw.armed()
    s.lose()
    monkeypatch.setattr(Latches, "trip", full)
    s.run(80)
    assert s.paged("DATABASE_LOST_NOT_LATCHED") == s.paged("LATCH_UNREADABLE") == 1


def test_db5_a_second_outage_on_the_same_day_is_paged_again(tmp_path: Path) -> None:
    """Under a code of its own: core sends one page a key in half an hour."""
    s = Sim(tmp_path)
    s.lose()
    s.run(100)
    assert s.paged("LATCH_DATABASE_LOST") == s.paged("DATABASE_LOST_STOP_KEPT_T1") == 1
    s.store.down = False
    s.run_for(30)
    s.lose()
    s.run(100)
    assert s.paged("LATCH_DATABASE_LOST") == s.paged("DATABASE_LOST_STOP_KEPT_T1") == 1
    assert s.paged("LATCH_DATABASE_LOST_2") == s.paged("DATABASE_LOST_STOP_KEPT_2_T1") == 1


def test_db2_the_shipped_start_is_45_s_and_three_missed_renewals() -> None:
    from quantdesk_execution.risk import database_lost as mod

    assert (mod.START_S, mod.FAILED_RENEWALS) == (45.0, 3)


def test_db3_the_slowest_call_counts_for_two_minutes_and_with_none_the_longest_one_can_take(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    rule = s.r.gw.database_lost
    rule._calls.clear()
    assert rule.cut_off_s() == 110 - 20 - 5 - 5 * 10
    rule.took(8.0)
    s.r.clock.t += dt.timedelta(seconds=119)
    rule.took(0.2)
    assert rule.cut_off_s() == 110 - 20 - 5 - 5 * 8
    s.r.clock.t += dt.timedelta(seconds=2)
    assert rule.cut_off_s() == 70


def test_db3_the_time_a_broker_takes_for_an_order_is_measured_too(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.call_s = lambda _age, name: 8.0 if name == "place" else 0.2
    s.r.gw.database_lost._calls.clear()
    s.r.submit(s.r.intent("flatten", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET"))
    assert s.r.gw.database_lost.cut_off_s() == 110 - 20 - 5 - 5 * 8


def test_db3_an_exit_starts_only_with_time_for_the_five_calls_up_to_its_sell(tmp_path: Path) -> None:
    for left, starts in ((9.0, False), (11.0, True)):
        s = Sim(tmp_path / f"{left}", call_s=0.2)
        s.lose()
        s.r.quotes.q.pop(OCC)  # the rule's own close waits
        s.run(50)
        rule = s.r.gw.database_lost
        rule.took(2.0)
        assert rule.cut_off_s() == 70
        s.r.clock.t += dt.timedelta(seconds=70 - left - s.age)
        assert s.r.oms._too_late(s.t) is not starts


def test_db2_missed_renewals_before_a_good_one_are_not_counted_after_it(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    for _ in range(5):
        s.poll()
    s.store.down = False
    s.poll()
    s.store.down = True
    s.poll()
    assert s.r.gw.database_lost._failed == 1
    one_slow_call(s, 18.0)
    asked = s.r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
    assert "held" not in s.r.submit(asked).detail


def test_db3_a_stop_for_fewer_lots_than_held_is_not_told_as_kept(tmp_path: Path) -> None:
    s = Sim(tmp_path, lots=2)
    s.lose()
    s.r.quotes.q.pop(OCC)
    s.run(60)
    s.r.clock.t += dt.timedelta(seconds=70 - s.age)  # past the cut-off: nothing may be cancelled to put it right
    s.r.b.orders[s.t.stop_broker_id].qty = 1
    s.run(WINDOW_S + 10)
    assert s.paged("DATABASE_LOST_STOP_KEPT") == 0 and s.paged("DATABASE_LOST_NO_STOP") == 1


def test_db3_a_stop_that_cannot_be_read_until_the_window_ends_is_paged(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.r.quotes.q.pop(OCC)
    real = s.r.b.get

    def get(oid: str, *, priority: bool = False) -> Any:
        if s.age > 60:
            raise TransportError("no answer")
        return real(oid, priority=priority)

    s.r.b.get = get  # type: ignore[method-assign,assignment]
    s.run(WINDOW_S - 5)
    assert s.paged("DATABASE_LOST_STOP_KEPT") == s.paged("DATABASE_LOST_NO_STOP") == 0  # not known yet
    s.run(WINDOW_S + 10)
    assert s.paged("DATABASE_LOST_NO_STOP") == 1


def test_db3_a_page_goes_out_without_its_trades_number_when_that_cannot_be_saved(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from quantdesk_execution.oms.trades import TradeStore

    s = Sim(tmp_path)

    def full(*_: Any, **__: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(TradeStore, "save", full)
    assert not s.t.page_no  # nothing has been paged about it yet
    s.r.gw.database_lost._say(s.t, "DATABASE_LOST_NO_STOP")
    assert s.r.pages.count("DATABASE_LOST_NO_STOP") == 1


def test_db5_a_fault_in_the_rule_itself_is_paged_and_the_poll_goes_on(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.r.gw.database_lost._poll = lambda: 1 / 0  # type: ignore[assignment,method-assign]
    s.poll()
    s.poll()
    assert s.paged("DATABASE_LOST_CHECK_FAILED") == 1


def test_db3_three_missed_renewals_put_a_slow_brokers_cut_off_in_force_before_45_s(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.store.fail_s = 0.0
    s.lose()
    for _ in range(3):
        s.poll()
    s.r.gw.database_lost.took(10.0)  # a broker that can take 10 s: its cut-off is 35 s
    s.r.clock.t += dt.timedelta(seconds=36 - s.age)
    asked = s.r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
    assert s.r.submit(asked).detail["held"] == "EXIT_DEFERRED_DATABASE_LOST"
    assert s.age < 45 and s.log == [] and s.stop_rests()


def test_db5_a_process_without_a_lease_tries_no_close_at_all(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.r.holder = "execution.serve2"
    s.r.restart()
    s.t = s.r.oms.trades[s.t.trade_id]
    before = len(s.t.notes)
    s.run_for(80)
    assert s.latched and s.r.lease.token is None
    assert s.log == [] and s.t.notes[before:] == []


def test_db3_an_exit_held_for_another_reason_is_not_told_as_held_by_the_cut_off(tmp_path: Path) -> None:
    """And is not carried out by itself afterwards: its engine posts it again, as ever."""
    s = Sim(tmp_path)
    s.r.quotes.q.pop(OCC)
    asked = s.r.intent("flatten", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
    res = s.r.submit(asked)
    assert res.detail["flat"] is False and "held" not in res.detail
    s.r.clock.t += dt.timedelta(seconds=30)
    s.lose()
    s.run(100)
    assert "EXIT_DEFERRED_DATABASE_LOST" not in s.t.held_exits[asked["intent_id"]]["codes"]
    s.r.quotes.set(OCC, "1.95", "2.05")
    s.log.clear()
    s.store.down = False
    for _ in range(4):
        s.poll()
    assert s.r.lease.held() and s.sent("place", "limit") == [] and s.stop_rests()


def test_db3_an_entry_taken_for_absent_that_the_broker_has_is_cancelled_at_the_next_poll(tmp_path: Path) -> None:
    s = entering(tmp_path, call_s=0.2)
    s.run(40)
    s.r.clock.t += dt.timedelta(seconds=80 - s.age)  # past the cut-off: the close itself cancels nothing any more
    assert s.log == []
    s.t.state = "absent"  # and the stream has just shown the order: its leg is live, the trade not read again yet
    s.poll()
    assert s.sent("cancel", "limit") and s.t.state == "aborted"


def test_db3_no_cancel_of_an_entry_reaches_the_broker_after_the_window(tmp_path: Path) -> None:
    for tenth in range(20, 80, 5):
        s = entering(tmp_path / f"{tenth}", call_s=tenth / 10)
        s.r.b._cancel_now = lambda _rec: None  # type: ignore[method-assign,assignment]  # taken, and it never lands
        s.run(WINDOW_S + 20)
        assert s.sent("cancel", "limit") and max(s.sent("cancel", "limit")) < WINDOW_S, tenth


def test_db3_a_stop_the_broker_refuses_is_paged_at_once_and_not_at_the_windows_end(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    real = s.r.b.place

    def place(req: Any) -> Any:
        if req.type == "stop" and s.age >= 70:
            raise BrokerRejected(422, "refused")
        return real(req)

    s.r.b.place = place  # type: ignore[method-assign]
    s.run(82)
    assert not s.working("stop") and s.paged("DATABASE_LOST_NO_STOP_T1") == 1


def test_db5_a_sale_that_ends_a_poll_after_the_database_is_back_is_paged_as_sold(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.poll_until(lambda: bool(s.working("limit")))
    s.store.down = False
    s.poll()
    assert s.t.active and s.working("limit") and s.paged("DATABASE_LOST_SOLD_T1") == 0
    s.r.b.fill(s.t.exit_cids[-1], "1.95")
    s.poll()
    assert s.t.state == "closed" and s.paged("DATABASE_LOST_SOLD_T1") == 1


@pytest.mark.parametrize(("age_s", "held"), [(19.0, False), (21.0, True)])
def test_db3_a_part_has_sixteen_calls_and_18_s_to_undo(tmp_path: Path, age_s: float, held: bool) -> None:
    s = Sim(tmp_path, lots=2)
    s.store.fail_s = 0.0
    s.lose()
    s.poll()
    s.r.gw.database_lost.took(2.0)  # 70 s less 18 s less 16 calls of 2 s: 20 s
    s.r.clock.t += dt.timedelta(seconds=age_s - s.age)
    s.t.stop_broker_id, stop = "", s.t.stop_broker_id  # its stop is off already: no calls on the way there
    assert s.r.oms._too_late(s.t, part=True) is held
    s.t.stop_broker_id = stop


def test_db3_a_stop_that_goes_missing_after_the_cut_off_uses_up_no_try(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.r.quotes.q.pop(OCC)
    s.lose()
    s.at = [(at, lambda: s.r.b._cancel_now(s.r.b.orders[s.t.stop_broker_id])) for at in (75.0, 80.0, 85.0, 90.0, 95.0)]
    s.run(WINDOW_S)
    assert len(s.sent("place", "stop")) == 5 and s.stop_rests()
    assert s.t.rerests == 0 and not s.t.protect_given_up


def test_db3_a_raised_stop_the_broker_refuses_after_the_cut_off_goes_back_to_its_old_price_in_the_same_poll(
    tmp_path: Path,
) -> None:
    s = Sim(tmp_path)
    s.r.quotes.q.pop(OCC)
    s.lose()
    s.run(75)
    real = s.r.b.place

    def place(req: Any) -> Any:
        if req.type == "stop" and req.stop_price != s.t.stop_price:
            raise BrokerRejected(422, "refused")
        return real(req)

    s.r.b.place = place  # type: ignore[method-assign]
    s.t.stop_deferred = Decimal("1.70")
    s.r.b._cancel_now(s.r.b.orders[s.t.stop_broker_id])
    s.poll()
    assert s.stop_rests() and s.t.stop_deferred is None


def test_db3_a_part_whose_stops_cancel_took_too_long_is_not_sold(tmp_path: Path) -> None:
    s = Sim(tmp_path, lots=2)
    s.lose()
    s.poll()
    s.call_s = lambda _age, name: 10.0 if name == "cancel" and not s.sent("cancel") else 0.2
    part = s.r.intent("exit", engine="options_clone", option=True, qty=1, limit=1.9, stop=None, reason="TARGET")
    res = s.r.submit(part)
    assert s.sent("cancel", "stop") and s.age < 35  # not the cut-off itself, and the close has not started
    assert res.detail["held"] == "EXIT_DEFERRED_DATABASE_LOST"
    assert s.sent("place", "limit") == [] and s.stop_rests(2)


def test_db3_a_broker_that_cannot_be_reached_after_the_sell_went_out_is_paged(tmp_path: Path) -> None:
    s = Sim(tmp_path)
    s.lose()
    s.run(46)
    s.poll_until(lambda: bool(s.working("limit")))

    def dead(*a: Any, **k: Any) -> Any:
        raise TransportError("ConnectError")

    for name in CALLS:
        setattr(s.r.b, name, dead)
    s.run(WINDOW_S + 20)
    assert s.paged("DATABASE_LOST_NO_STOP") == 1


def test_db3_a_healthy_database_changes_nothing_for_a_slow_broker(tmp_path: Path) -> None:
    """The cut-off is for an outage: with the lease renewed, kill 3 sells however slow the broker is."""
    s = Sim(tmp_path, call_s=10.0)
    s.sells_fill = True
    s.r.kill(3, "options_clone")
    for _ in range(4):
        s.poll()
    assert s.t.state == "closed" and s.t.exit_reason == "KILL_3" and not s.latched
