"""Joined (f): the bot restarts, has forgotten the exit it had posted, and posts a second one under a new id for the same
lots. Whatever became of the first, each lot is sold once, never more is on sale than held, and a stop rests whenever no
sell works. The order service runs on; its own disk may be full as well."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
from quantdesk_core import ledger

from doubles.night import Lots, NightRig, run, sells
from doubles.rig import OCC
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.oms.manager import OmsConfig
from quantdesk_execution.oms.trades import Trade
from unit.test_database_lost import Store
from unit.test_exit_saves_unwritten import Disk, always

ENGINE = "options_clone"
UNKNOWN_FOR_S = 120  # after the first lookup that answers, an order it does not show is taken as never arrived
DARK_S = 20  # how long what held or hid the first exit lasts after the second one is posted
POLL_S = 5


def _no_space(*_a: Any, **_k: Any) -> None:
    raise ledger.LedgerWriteError("no space left on device")


def _trade(tmp_path: Path, lots: int) -> tuple[NightRig, Trade]:
    r = NightRig(tmp_path, cfg=OmsConfig())
    r.lease_store = Store(r.clock)
    r.build()
    r.arm(per_trade_max_loss_usd=1000, per_day_max_loss_usd=5000, per_week_max_loss_usd=9000)
    r.clock.sleep(1)
    r.quotes.set(OCC, "1.95", "2.05")
    doc = r.intent(engine=ENGINE, option=True, qty=lots, limit=2.0, stop=1.5, max_loss=100 + 200 * lots)
    res = r.submit(doc)
    assert res.status == "accepted", res.codes
    t = r.trade(doc)
    r.b.fill(t.entry_cid, "2.00")
    r.gw.poll()
    run(r, 10)
    assert t.state == "open" and t.held == lots and sum(x.qty for x in r.b.resting_stops(OCC)) == lots
    return r, t


def _doc(r: NightRig, kind: str, qty: int) -> dict[str, Any]:
    r.clock.sleep(0.01)
    return r.intent(kind, engine=ENGINE, option=True, qty=qty, limit=1.9, stop=None, reason="TIME")


class First:
    """The first exit, brought to one state; `over()` ends what kept it there."""

    def __init__(self, r: NightRig, t: Trade, state: str, doc: dict[str, Any]) -> None:
        self.r, self.t, self.state = r, t, state
        self._undo: list[Any] = []
        getattr(self, f"_{state}")(doc)

    def _sell(self) -> Any:
        (sell,) = [x for x in sells(self.r, OCC) if x.status in ("new", "accepted", "partially_filled")]
        return sell

    def _post_and_leave_working(self, doc: dict[str, Any]) -> None:
        self.r.oms.past_deadline, real = (lambda: True), self.r.oms.past_deadline  # type: ignore[method-assign]
        self.r.submit(doc)
        self.r.oms.past_deadline = real  # type: ignore[method-assign]

    def _working(self, doc: dict[str, Any]) -> None:
        self._post_and_leave_working(doc)
        assert self._sell()

    def _filled_not_booked(self, doc: dict[str, Any]) -> None:
        self._post_and_leave_working(doc)
        held = self.t.held
        self.r.b.fill(self._sell().id, "1.90")
        assert self.t.held == held  # the order service has not seen it

    def _lost(self, doc: dict[str, Any], how: str) -> None:
        r, real = self.r, self.r.b.get_by_client_id

        def dark(*_a: Any, **_k: Any) -> Any:
            raise TransportError("ReadTimeout")

        def once(req: Any) -> None:
            if req.side == "sell" and req.type == "limit" and r.b.get_by_client_id is not dark:
                r.b.fail_next_place = how
                r.b.get_by_client_id = dark  # type: ignore[method-assign]

        def back() -> None:
            r.b.get_by_client_id = real  # type: ignore[method-assign]

        r.b.on_place.append(once)
        self._post_and_leave_working(doc)
        r.b.on_place.remove(once)
        self._undo.append(back)
        assert r.oms._working_sell(self.t).unresolved

    def _in_doubt_arrived(self, doc: dict[str, Any]) -> None:
        self._lost(doc, "lost_response")

    def _in_doubt_filled(self, doc: dict[str, Any]) -> None:
        self._lost(doc, "lost_response")
        self.r.b.fill(self._sell().id, "1.90")

    def _in_doubt_never_arrived(self, doc: dict[str, Any]) -> None:
        self._lost(doc, "never_arrived")

    def _held_by_the_cut_off(self, doc: dict[str, Any]) -> None:
        store: Any = self.r.lease_store
        store.down = True
        run(self.r, 85, every=2.0)
        res = self.r.submit(doc)
        assert res.detail.get("held") == "EXIT_DEFERRED_DATABASE_LOST", (res, self.t.notes[-3:])
        self._undo.append(lambda: setattr(store, "down", False))

    def _held_by_an_unread_stop(self, doc: dict[str, Any]) -> None:
        b, real = self.r.b, self.r.b.get

        def dark(*_a: Any, **_k: Any) -> Any:
            raise TransportError("ReadTimeout")

        b.get = dark  # type: ignore[method-assign,assignment]
        self.r.submit(doc)
        assert not sells(self.r, OCC)
        self._undo.append(lambda: setattr(b, "get", real))

    def over(self) -> None:
        for f in self._undo:
            f()


STATES = (
    "working",
    "filled_not_booked",
    "in_doubt_arrived",
    "in_doubt_filled",
    "in_doubt_never_arrived",
    "held_by_the_cut_off",
    "held_by_an_unread_stop",
)


@pytest.mark.parametrize("full", [False, True], ids=["disk_ok", "disk_full"])
@pytest.mark.parametrize("buys", ["bought", "nobody_buys"])
@pytest.mark.parametrize(
    ("lots", "first", "second", "goal"),
    [
        (1, ("exit", 1), ("flatten", 1), 1),
        (1, ("flatten", 1), ("flatten", 1), 1),
        (1, ("exit", 1), ("exit", 1), 1),
        (2, ("exit", 1), ("flatten", 2), 2),
        (2, ("exit", 1), ("exit", 1), 1),
    ],
    ids=["exit-flatten", "flatten-flatten", "exit-exit", "one_of_two-flatten", "one_of_two-one_of_two"],
)
@pytest.mark.parametrize("state", STATES)
def test_joined_a_second_exit_under_a_new_id_sells_each_lot_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    state: str,
    lots: int,
    first: tuple[str, int],
    second: tuple[str, int],
    goal: int,
    buys: str,
    full: bool,
) -> None:
    r, t = _trade(tmp_path, lots)
    if full:
        Disk(monkeypatch, r).full = always
        monkeypatch.setattr(ledger, "append", _no_space)
    seen = Lots(r)
    begun = First(r, t, state, _doc(r, *first))
    doc = _doc(r, *second)
    answers = [r.submit(doc)]
    if buys == "bought":
        r.fill_sells_when_sleeping(OCC)
    end = r.clock() + dt.timedelta(seconds=300)
    dark_until = r.clock() + dt.timedelta(seconds=DARK_S)
    while r.clock() < end:
        if r.clock() >= dark_until:
            begun.over()
        run(r, POLL_S)
        answers.append(r.submit(dict(doc)))  # posted again until it is answered as done
    sold = lots - r.b.held_qty(OCC)
    print(
        "\nF",
        state,
        f"{first}->{second} of {lots}",
        buys,
        "full" if full else "ok",
        "sold",
        sold,
        "held",
        t.held,
        t.state,
        "sells",
        len(sells(r, OCC)),
        "bare",
        seen.bare.get(OCC, 0.0),
        "over",
        seen.oversold,
        "stops",
        sum(x.qty - x.filled for x in r.b.resting_stops(OCC)),
        [(a.status, a.codes) for a in (answers[0], answers[-1])],
    )
    assert not seen.oversold and t.held == r.b.held_qty(OCC)
    assert sold == goal if buys == "bought" else sold <= goal
    assert seen.bare.get(OCC, 0.0) <= (
        DARK_S + UNKNOWN_FOR_S + 2 * POLL_S if state == "in_doubt_never_arrived" else POLL_S
    )
