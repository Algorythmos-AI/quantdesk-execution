"""S4d: two trades of one contract, no lot in the account that no trade owns. Trade A's stop fills as its exit asks for
the cancel, and neither the lookups nor the order list tell. Does A sell the lot of trade B?"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from probe_s4_directed import A, _ready
from quantdesk_execution.broker import statuses


def _second(r: Any, engine: str) -> tuple[Any, list[str]]:
    doc = r.intent(engine=engine, symbol="ABC", option=True, occ=A, qty=1, limit=2.0, stop=1.5, max_loss=300, ttl=600,
                   reason="SETUP2")
    r.gw._view()
    r.gw.reconcile_clean = True
    res = r.submit(doc)
    return r.oms.trades.get(doc["intent_id"]), list(res.codes)


def _of(r: Any, t: Any) -> tuple[int, int, int]:
    """of this trade: bought, sold, sold or still able to sell"""
    o = {c: r.b.orders[r.b.by_cid[c]] for c in (t.entry_cid, *t.exit_cids, *t.protect_cids) if c in r.b.by_cid}
    s = [x for x in o.values() if x.side == "sell"]
    return (sum(x.filled for x in o.values() if x.side == "buy"), sum(x.filled for x in s),
            sum(x.qty if statuses.can_fill(x.status) else x.filled for x in s))


def test_r1_the_same_engine(tmp_path: Path) -> None:
    for i, state in enumerate(("working", "filled")):
        d = tmp_path / str(i)
        d.mkdir()
        r = _ready(d)
        r.enter("ABC", qty=1, fill=state == "filled", ttl=600)
        t, codes = _second(r, "options_clone")
        print(f"\nR1 first trade's buy {state}: second entry of the same engine -> {'taken' if t else 'refused'} {codes}")


@pytest.mark.parametrize("lst", ["ok", "no_newest", 504])
@pytest.mark.parametrize("ids", [504, 404])
@pytest.mark.parametrize("b", ["bought, not booked", "held", "sold, not booked"])
def test_r2_two_engines(tmp_path: Path, b: str, ids: int, lst: Any) -> None:
    r = _ready(tmp_path)
    ta = r.enter("ABC", qty=1, fill=False, ttl=600)
    tb, codes = _second(r, "gap_hunter")
    if tb is None:
        print(f"\nR2 {b}: the second entry was refused {codes}")
        return
    r.b.fill(ta.entry_cid, "2.00")
    if b != "bought, not booked":
        r.b.fill(tb.entry_cid, "2.00")
    for _ in range(10):
        r.remember()
        r.one_poll()
    dead, own = [False], ta.stop_broker_id
    hit = [False]

    def f(k: str, key: str) -> Any:
        if k == "cancel" and key == own and not hit[0]:
            hit[0] = True
            if statuses.can_fill(r.b.orders[own].status):
                r.b.fill(own, "1.5")
        if dead[0] and k in ("id", "cid"):
            return ids
        return lst if dead[0] and k == "list" and lst != "ok" else None

    r.fault = f
    if b == "sold, not booked":
        def sells() -> None:
            for x in list(r.b.orders.values()):
                if x.cid in tb.exit_cids or (x.type == "limit" and x.side == "sell" and x.status == "new" and not hit[0]):
                    if statuses.can_fill(x.status) and r.b.held_qty(A) >= 1:
                        dead[0] = True
                        r.b.fill(x.id, "1.9")
        r.on_time.append(sells)
        r.submit(r.intent("exit", engine="gap_hunter", symbol="ABC", option=True, occ=A, qty=1, limit=1.9, stop=None, reason="TIME"))
        r.on_time.remove(sells)
    dead[0] = True
    if b == "bought, not booked":
        r.b.fill(tb.entry_cid, "2.00")
    a = r.clock()
    at = lambda: (r.clock() - a).total_seconds()  # noqa: E731
    over: list[Any] = []

    def look() -> None:
        for n, t in (("A", ta), ("B", tb)):
            v = _of(r, t)
            if v[2] > v[0] and (not over or over[-1][1:] != (n, *v)):
                over.append((round(at(), 1), n, *v))

    r.on_time.append(look)
    while at() < 200:
        if at() > 120:
            dead[0] = False
        if 6 <= at() < 120:
            r.submit(r.ex("ABC", 1))
        r.remember()
        r.one_poll()
        look()
    print(f"\nR2 B {b}, lookups {ids}, list {lst}: {'OVER' if over else 'ok'} (at, trade, bought, sold, sold+on sale) {over[:4]} end A {ta.state} {_of(r, ta)} B {tb.state} {_of(r, tb)} account {r.b.held_qty(A)} pages {sorted({p for p in r.pages if '_T' not in p})}")
