"""A read the broker refuses (403): the trade it holds, the calls it takes, and another trade that needs a stop or a close."""
from __future__ import annotations

import os
from typing import Any

import pytest
from doubles.rig import Rig
from quantdesk_execution.broker.base import BrokerRejected

NEED = pytest.mark.parametrize("need", ["stop", "kill3"])


def polls(r: Rig, n: int) -> None:
    for _ in range(n):
        r.clock.sleep(2.0)
        r.beat()
        r.gw.poll()


def by(r: Rig, symbol: str) -> Any:
    (t,) = [t for t in r.oms.trades.values() if t.symbol == symbol]
    return t


def served(r: Rig, n: int, seen: dict[str, Any], done: Any) -> float | None:
    """`n` polls as the serve loop makes them: one that raises is counted and the loop goes on. Seconds until `done`."""
    start, views = r.clock(), r.gw.last_view
    for _ in range(n):
        try:
            polls(r, 1)
        except Exception as e:  # noqa: BLE001
            seen["raised"] = seen.get("raised", 0) + 1
            seen["error"] = repr(e)[:60]
        now = (r.clock() - start).total_seconds()
        for p in r.pages:
            seen.setdefault("pages", {}).setdefault(p, now)
        if r.gw.last_view != views:
            views, seen["_at"] = r.gw.last_view, now
        seen["no_view"] = max(seen.get("no_view", 0.0), now - seen.get("_at", 0.0))
        if done():
            return now
    return None


def refuse(r: Rig, name: str, ids: set[str]) -> None:
    real = getattr(r.b, name)

    def read(x: str, *, priority: bool = False) -> Any:
        if x in ids:
            raise BrokerRejected(403, "read refused")
        return real(x, priority=priority)

    setattr(r.b, name, read)


def held_trades(tmp_path: Any, symbols: list[str]) -> tuple[Rig, set[str]]:
    """Each of `symbols` has a raised stop, so a new process reads its entry; DEF keeps the stop made with its entry."""
    r = Rig(tmp_path)
    r.arm(max_positions=4)
    for s in [*symbols, "DEF"]:
        r.entered(symbol=s, qty=10)
    for s in symbols:
        assert r.submit(r.intent("protect", symbol=s, stop=19.5, reason="TRAIL")).status == "accepted"
    entries = {o.parent for o in r.b.orders.values() if o.symbol in symbols and o.parent}
    assert len(entries) == len(symbols)
    r.clock.sleep(120)
    r.holder = "execution.serve.2"
    r.restart()
    r.oms.s.confirm_polls = 20
    return r, entries


@NEED
@pytest.mark.parametrize("held", [0, 1, 2, 3])
def test_behind_the_budget(tmp_path: Any, monkeypatch: pytest.MonkeyPatch, held: int, need: str) -> None:
    """How long does DEF wait for its stop or its close while `held` trades ask a refused read at every poll?"""
    from quantdesk_execution.broker.budget import protective_floor
    from unit.test_budget_floor import _metered

    monkeypatch.setattr(os, "fsync", lambda fd: None)
    r, entries = held_trades(tmp_path, ["ABC", "GHI", "JKL"][:held])
    refuse(r, "get", entries)
    bud, log = _metered(r)
    bud.set_floor(protective_floor(4))
    seen: dict[str, Any] = {}
    served(r, 60, seen, lambda: False)
    before, start = len(log), r.clock()
    if need == "stop":
        r.b._cancel_now(r.b.resting_stops("DEF")[0])
    else:
        r.fill_sells_when_sleeping("DEF")
        r.fill_sells_when_sleeping("DEF", "market", "19.8")
        r.kill(3)
    took = served(r, 300, seen, lambda: bool(r.b.resting_stops("DEF")) if need == "stop" else by(r, "DEF").state == "closed")
    mins = max((r.clock() - start).total_seconds() / 60, 0.01)
    late = log[before:]
    print(f"\nRESULT budget held={held} need={need}: DEF done after {took} s; longest without a view {seen['no_view']} s; "
          f"held now {len(r.oms.unread)}; refused by the budget {sum(x[1] == 'refused' for x in log)}; "
          f"order reads a minute {sum(x[0] == 'get' for x in late) / mins:.0f}; raised {seen.get('raised', 0)}")
    print("   pages", seen["pages"], "DEF", by(r, "DEF").notes[-3:])


@NEED
def test_the_held_trade_s_own_stop_ends(tmp_path: Any, monkeypatch: pytest.MonkeyPatch, need: str) -> None:
    """The held trade loses the stop that rests: when is the owner told, and what happens when the read answers?"""
    monkeypatch.setattr(os, "fsync", lambda fd: None)
    r, entries = held_trades(tmp_path, ["ABC"])
    refuse(r, "get", entries)
    seen: dict[str, Any] = {}
    served(r, 5, seen, lambda: False)
    r.pages.clear()
    seen.clear()
    r.b._cancel_now(r.b.resting_stops("ABC")[0])
    if need == "kill3":
        r.kill(3)
    end = served(r, 300, seen, lambda: bool(r.b.resting_stops("ABC")))
    print(f"\nRESULT own need={need}: stop again after {end} s; {by(r, 'ABC').state} held {by(r, 'ABC').held}; "
          f"raised {seen.get('raised', 0)}; new pages {seen.get('pages')}")
    entries.clear()  # the read answers
    r.fill_sells_when_sleeping("ABC")
    r.fill_sells_when_sleeping("ABC", "market", "19.8")
    end = served(r, 60, seen, lambda: bool(r.b.resting_stops("ABC")) or by(r, "ABC").state == "closed")
    sold = sum(o.filled for o in r.b.orders.values() if o.symbol == "ABC" and o.side == "sell")
    print(f"   answered: done after {end} s, {by(r, 'ABC').state}, sold {sold}, held back {len(r.oms.unread)}")
    assert sold <= 10


@NEED
@pytest.mark.parametrize("refused", [False, True])
def test_a_refused_lookup_of_an_order_in_doubt(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, refused: bool, need: str
) -> None:
    """An entry whose answer was lost is looked up by its client id. That lookup is refused: does the poll go on for DEF?"""
    monkeypatch.setattr(os, "fsync", lambda fd: None)
    r = Rig(tmp_path)
    r.arm(max_positions=4)
    r.entered(symbol="DEF", qty=10)
    r.quotes.set("ABC", "19.99", "20.01")
    r.b.fail_next_place = "never_arrived"
    doc = r.intent(symbol="ABC", qty=10)
    if refused:
        monkeypatch.setattr(r.b, "get_by_client_id", _only(r, "DEF"))
    try:
        print("\nentry", r.submit(doc).status)
    except Exception as e:  # noqa: BLE001
        print("\nentry raised", repr(e)[:80])
    in_doubt = [x.cid for x in r.outbox.legs.values() if x.unresolved]
    seen: dict[str, Any] = {}
    if need == "stop":
        r.b._cancel_now(r.b.resting_stops("DEF")[0])
    else:
        r.fill_sells_when_sleeping("DEF")
        r.kill(3)
    took = served(r, 150, seen, lambda: bool(r.b.resting_stops("DEF")) if need == "stop" else by(r, "DEF").state == "closed")
    print(f"RESULT lookup refused={refused} need={need}: in doubt {len(in_doubt)}; DEF done after {took} s; "
          f"polls that raised {seen.get('raised', 0)} {seen.get('error', '')}; pages {seen.get('pages')}")


def _only(r: Rig, symbol: str) -> Any:
    """Every lookup by client id is refused but the ones of `symbol`'s own orders."""
    real = r.b.get_by_client_id

    def read(cid: str, *, priority: bool = False) -> Any:
        o = r.b.orders.get(r.b.by_cid.get(cid, ""))
        if o is None or o.symbol != symbol:
            raise BrokerRejected(403, "read refused")
        return real(cid, priority=priority)

    return read
