"""S4c: a stop that filled and nobody tells; what a closed trade leaves; fills of a buy that ended."""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
from typing import Any

import httpx
import pytest

from probe_s4_directed import A, _ready
from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.stream import TradeUpdate


def sold(r: Any, s: str = A) -> tuple[int, int, int]:
    """bought, sold, sold or still able to sell"""
    o = [x for x in r.b.orders.values() if x.symbol == s]
    return (sum(x.filled for x in o if x.side == "buy"), sum(x.filled for x in o if x.side == "sell"),
            sum(x.qty if statuses.can_fill(x.status) else x.filled for x in o if x.side == "sell"))


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("how", ["exit", "kill3", "none"])
def test_q1(tmp_path: Path, how: str, lax: bool) -> None:
    n = 0
    for i, (qty, free, ids, lst, part, moment) in enumerate(
        (q, f, a, b, p, m) for q in (1, 2) for f in (0, 1) for a in (504, 404) for b in ("ok", "no_newest", "stale", 504)
        for p in (None, 1) for m in ("at the cancel", "before") if not (p and q == 1)):
        if how == "none" and moment == "at the cancel":
            continue
        n += 1
        d = tmp_path / str(i)
        d.mkdir()
        r = _ready(d)
        r.enter("ABC", qty=qty)
        r.b.pos[A][0] += free
        for _ in range(12):
            r.remember()
            r.one_poll()
        r.lax = lax
        a = r.clock()
        at = lambda: (r.clock() - a).total_seconds()  # noqa: E731,B023
        stop = r.b.resting_stops(A)[0]
        hit = [False]

        def go() -> None:
            if not hit[0]:
                hit[0] = True
                r.b.fill(stop.id, "1.5", part)

        def f(k: str, key: str) -> Any:
            if k == "cancel" and key == stop.id and moment == "at the cancel":
                go()
            if not hit[0] or at() > 120:
                return None
            if k in ("id", "cid"):
                return ids
            return lst if k == "list" and lst != "ok" else None

        r.fault = f
        if moment == "before":
            go()
        over: list[Any] = []

        def look() -> None:
            b, s, c = sold(r)
            if c > b and (not over or over[-1][1:] != (b, s, c)):
                over.append((round(at(), 1), b, s, c))

        r.on_time.append(look)
        if how == "kill3":
            r.kill(3)
        bare = worst = 0.0
        while at() < 200:
            if how == "exit" and at() < 120:
                r.submit(r.ex("ABC", qty))
            r.remember()
            r.one_poll()
            look()
            b, s, c = sold(r)
            bare = bare + 2 if c < b else 0.0
            worst = max(worst, bare)
        if over:
            print(f"\nQ1 OVER {how} lax={lax} held {qty} free {free} lookups {ids} list {lst} stop filled {part or 'whole'} {moment}: (at,bought,sold,sold+on sale) {over[:3]} pages {sorted(p for p in r.pages if '_T' not in p)}")
        if worst > 30:
            print(f"\nQ1 BARE {worst} {how} lax={lax} held {qty} free {free} lookups {ids} list {lst} stop filled {part or 'whole'} {moment}")
    print(f"\nQ1 {how} lax={lax} cases {n}")


def _late_sell(r: Any, late: float) -> None:
    """The exit's send times out; the broker carries it out `late` seconds after it and it fills."""
    real, seen = r._place, []

    def place(body: Any) -> Any:
        if body["side"] == "sell" and body["type"] == "limit" and not seen:
            seen.append(body)

            def take() -> None:
                if real(body).status_code == 200:
                    r.b.fill(r.b.by_cid[body["client_order_id"]], str(body["limit_price"]))

            r.late.append((r.clock() + dt.timedelta(seconds=late), take))
            raise httpx.ReadTimeout("lost")
        return real(body)

    r._place = place


@pytest.mark.parametrize("cancel", ["lands", "pending", "refused", "lost"])
@pytest.mark.parametrize("beside", ["nothing", "exit of another trade", "stop of another trade"])
def test_q2_leftover_and_the_budget(tmp_path: Path, cancel: str, beside: str) -> None:
    r = _ready(tmp_path)
    r.enter("ABC", qty=1)
    r.b.pos[A][0] += int(os.environ.get("S4_FREE", "1"))
    r.lax = os.environ.get("S4_LAX") == "1"
    D = A.replace("ABC", "DEF")
    if beside != "nothing":
        r.gw._view()
        r.gw.reconcile_clean = True
        r.enter("DEF", qty=1)
    for _ in range(5):
        r.one_poll()
    _late_sell(r, 130)
    a = r.clock()
    at = lambda: (r.clock() - a).total_seconds()  # noqa: E731
    r.submit(r.ex("ABC", 1))
    t = next(x for x in r.oms.trades.values() if x.symbol == A)
    plain = r._cancel

    def slow(oid: str) -> Any:
        o = r.b.orders[oid]
        if at() < 100 or o.symbol != A or o.type != "stop":
            return plain(oid)
        if cancel == "pending":
            o.status = "pending_cancel"
            return httpx.Response(204)
        if cancel == "refused":
            return httpx.Response(429, json={}, headers={"retry-after": "2"})
        if cancel == "lost":
            raise httpx.ReadTimeout("lost")
        return plain(oid)

    r._cancel = slow
    closed = gone = None
    asked = ok = None
    base = bare = 0.0
    while at() < 420:
        r.one_poll()
        if t.state == "closed" and closed is None:
            closed = at()
            r.pages.clear()
        left = [x for x in r.b.working(A) if x.type == "stop"]
        if closed and gone is None and not left:
            gone = at()
        if closed and beside.startswith("exit") and at() > closed + 30 and ok is None:
            asked = asked or at()
            r.submit(r.ex("DEF", 1))
            if [x for x in r.b.orders.values() if x.symbol == D and x.type == "limit" and x.side == "sell"]:
                ok = at()
        if closed and beside.startswith("stop") and at() > closed + 30:
            if asked is None:
                asked = at()
                r.b._cancel_now(r.b.resting_stops(D)[0])  # the broker ends it: it must rest again
            if ok is None and r.b.resting_stops(D):
                ok = at()
    mins: dict[int, dict[str, int]] = {}
    for c in r.calls:
        k = int((c[0] - a).total_seconds() // 60)
        mins.setdefault(k, {}).setdefault("all", 0)
        mins[k]["all"] += 1
        mins[k][c[1]] = mins[k].get(c[1], 0) + 1
    print(f"\nQ2 cancel {cancel}, beside {beside}: closed at {closed}, stop gone at {gone}, asked {asked} done {ok}, calls a minute {[mins[k]['all'] for k in sorted(mins)]} by id {[mins[k].get('id', 0) for k in sorted(mins)]} cancels {[mins[k].get('cancel', 0) for k in sorted(mins)]} pages {sorted(set(r.pages))}")


@pytest.mark.parametrize("state", ["open", "exit working", "closed"])
@pytest.mark.parametrize("ids", ["ok", "dead"])
def test_q3_fill_of_a_buy_that_ended(tmp_path: Path, state: str, ids: str) -> None:
    """A buy of 3 filled 1 and was cancelled, as told; the stream then tells it had filled 2. Told twice, then an old event."""
    r = _ready(tmp_path)
    r.gw.on_stream_state(True)
    t = r.enter("ABC", qty=3, fill=False, ttl=20)
    r.b.fill(t.entry_cid, "2.00", 1)
    e = r.b.rec(t.entry_cid)
    for _ in range(20):
        r.one_poll()
    first = (e.status, e.filled, t.state, t.held, r.books(A))
    old = r.b.view(e)
    if state != "open":
        r.submit(r.ex("ABC", 1))
        if state == "closed":
            for x in list(r.b.working(A)):
                if x.type == "limit":
                    r.b.fill(x.id, "1.9")
            for _ in range(10):
                r.one_poll()
    e.filled += 1
    r.b.pos.setdefault(A, [0, e.limit])
    r.b.pos[A][0] += 1
    if ids == "dead":
        r.fault = lambda k, key: 504 if k in ("id", "cid") else None
    for v in (r.b.view(e), r.b.view(e), old):
        r.gw._stream_q.append(TradeUpdate("fill", v, None, 0, None, "", ""))
    a = r.clock()
    over, bare, worst = [], 0.0, 0.0
    while (r.clock() - a).total_seconds() < 120:
        r.one_poll()
        b, s, c = sold(r)
        if c > b:
            over.append((b, s, c))
        bare = bare + 2 if c < b else 0.0
        worst = max(worst, bare)
    print(f"\nQ3 {state} lookups {ids}: first {first}; then trade {t.state} held {t.held} books {r.books(A)} over {over[:2]} bare {worst} pages {sorted(set(r.pages))}")
