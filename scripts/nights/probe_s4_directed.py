"""S4 directed probes. Each prints what came out, so base and tip can be compared."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from probe_s4_net import Died, NetRig, occ, where
from quantdesk_execution.broker.budget import SEND_RESERVE

A = occ("ABC")
DEAD = lambda *kinds: (lambda k, key: 504 if k in kinds else None)  # noqa: E731


def test_where() -> None:
    print("\nCOPY", where())


def _run(r: NetRig, s: float, until: Any = lambda: False, every: float = 2.0) -> float:
    a = r.clock()
    while (r.clock() - a).total_seconds() < s and not until():
        r.one_poll(every)
    return round((r.clock() - a).total_seconds(), 1)


def _covered(r: NetRig, c: str = A) -> bool:
    held, stop, sell, _ = r.books(c)
    return held > 0 and stop == held


def _ready(tmp_path: Path, **kw: Any) -> NetRig:
    r = NetRig(tmp_path, **kw)
    r.armed_up()
    return r


def _say(name: str, r: NetRig, *a: Any) -> None:
    print(f"\n{name}", *a, "books(held,stop,sell,buys)", r.books(A), "held by trades",
          [(t.state, t.held) for t in r.oms.trades.values()], "pages", sorted({p for p in r.pages if "_T" not in p}))


# ---- 1. an entry the outbox already knows, lookups by id dead ----------------------------------------------------
@pytest.mark.parametrize("part", [None, 1])
def test_a1_lost_answer_the_resolver_finds_it_filled(tmp_path: Path, part: int | None) -> None:
    r = _ready(tmp_path)
    r.fault = lambda k, key: "after" if k == "place" else (504 if k == "cid" else None)
    t = r.enter(qty=2, fill=False)
    r.b.fill(t.entry_cid, "2.00", part)
    if part:
        r.b._cancel_now(r.b.rec(t.entry_cid))
    r.fault = DEAD("id")
    took = _run(r, 600, lambda: _covered(r))
    _say(f"A1 part={part} stop after {took}", r)


@pytest.mark.parametrize("gap", [0, 90])
def test_a2_the_same_beside_a_later_entry(tmp_path: Path, gap: int) -> None:
    r = _ready(tmp_path)
    r.fault = lambda k, key: "after" if k == "place" else (504 if k == "cid" else None)
    t = r.enter(qty=2, fill=False, ttl=600)
    r.b.fill(t.entry_cid, "2.00")
    r.fault = DEAD("id")
    _run(r, 4)
    if gap:
        r.clock.sleep(gap)
    r.gw._view()
    r.gw.reconcile_clean = True
    try:
        r.enter("DEF", qty=1, fill=False, ttl=600)
    except AssertionError as e:
        print("\nA2 second entry refused", e)
    took = _run(r, 400, lambda: _covered(r))
    _say(f"A2 gap={gap} stop after {took}", r)


def test_a3_crash_between_the_fill_row_and_the_trade_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """the list itself told the fill; the process died before the trade's file had it"""
    r = _ready(tmp_path)
    t = r.enter(qty=2, fill=False)
    r.b.fill(t.entry_cid, "2.00")
    r.fault = DEAD("id", "cid")
    save = r.oms.store.save

    def dies(x: Any) -> None:
        if x.filled_qty or any(n[1] == "ENTRY_FROM_ORDER_LIST" for n in x.notes):
            raise Died
        save(x)

    r.oms.store.save = dies  # type: ignore[method-assign]
    died = False
    try:
        _run(r, 60, lambda: _covered(r))
    except Died:
        died = True
        r.restart()
    took = _run(r, 600, lambda: _covered(r))
    _say(f"A3 died={died} stop after {took}", r)


def test_a4_the_stream_told_the_fill_then_a_restart(tmp_path: Path) -> None:
    r = _ready(tmp_path)
    t = r.enter(qty=2, fill=False)
    r.b.fill(t.entry_cid, "2.00")
    r.outbox.evidence(t.entry_cid, r.b.view(r.b.rec(t.entry_cid)), "STREAM")
    r.restart()
    r.fault = DEAD("id")
    took = _run(r, 600, lambda: _covered(r))
    _say(f"A4 stop after {took}", r)


# ---- a stop whose send was lost, no crash: lookups by our id dead -------------------------------------------------
@pytest.mark.parametrize("arrived", [False, True])
@pytest.mark.parametrize("crash", [False, True])
def test_b1_a_lost_stop(tmp_path: Path, arrived: bool, crash: bool) -> None:
    r = _ready(tmp_path)
    t = r.enter(qty=2, fill=False)
    r.b.fill(t.entry_cid, "2.00")
    r.fault = lambda k, key: ("after" if arrived else "before") if k == "place" else (504 if k == "cid" else None)
    r.one_poll()
    r.fault = DEAD("cid")
    if crash:
        r.restart()
    took = _run(r, 900, lambda: _covered(r))
    _say(f"B1 arrived={arrived} crash={crash} stop after {took}", r)


@pytest.mark.parametrize("crash", [False, True])
def test_b2_a_lost_sell(tmp_path: Path, crash: bool) -> None:
    r = _ready(tmp_path)
    t = r.enter(qty=2)
    r.fault = lambda k, key: "before" if k == "place" else (504 if k == "cid" else None)
    r.submit(r.ex("ABC", 2))
    r.fault = DEAD("cid")
    if crash:
        r.restart()
    took = _run(r, 900, lambda: _covered(r) or r.books(A)[2] > 0)
    _say(f"B2 lost sell crash={crash} stop or sell after {took}", r)


# ---- one stuck order's lookup by our id holds back another trade's stop -------------------------------------------
@pytest.mark.parametrize("stuck_for", [None, 0, 60, 200])
def test_b3_another_trades_stop_behind_a_stuck_entry(tmp_path: Path, stuck_for: int) -> None:
    r = _ready(tmp_path)
    b = r.enter("DEF", qty=1, fill=False, ttl=600)
    r.fault = lambda k, key: "before" if k == "place" else (504 if k == "cid" else None)
    a = r.enter("ABC", qty=1, fill=False, ttl=600)  # never arrived; its lookups by our id get no answer
    bad = a.entry_cid
    if stuck_for is None:  # nothing stuck: how long it takes by itself
        bad = "nobody"
    r.fault = lambda k, key: 504 if k == "cid" and key == bad else None
    if stuck_for:
        _run(r, stuck_for)
    r.fault = lambda k, key: "before" if k == "place" else (504 if k == "cid" and key == bad else None)
    r.b.fill(b.entry_cid, "2.00")
    r.one_poll()
    r.fault = lambda k, key: 504 if k == "cid" and key == bad else None
    leg = next(x for x in r.outbox.legs.values() if x.kind == "protect")
    # the stop never arrived: 404 settles it in about 30 s when nothing else is stuck
    took = _run(r, 600, lambda: _covered(r, occ("DEF")))
    print(f"\nB3 stuck entry for {stuck_for}: the other trade's stop rests after {took}, first leg {leg.state}")


# ---- 3. the budget -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("busy", [0, 70, 80, 85, 90, 95])
@pytest.mark.parametrize("stuck", [0, 1, 2])
@pytest.mark.parametrize("how", ["exit", "kill3"])
def test_c1_an_exit_while_other_orders_are_stuck(tmp_path: Path, busy: int, stuck: int, how: str) -> None:
    """other trades' stops ended at the broker, their lookups fail fast; with the polls' own reads the service makes
    `busy` routine calls a minute; ABC is asked to close (posted again every 4 s, or kill 3); a sell fills at once"""
    r = _ready(tmp_path)
    r.enter("ABC", qty=2)
    others = [r.enter(s, qty=1) for s in ("DEF", "GHI")[:stuck]]
    bad = {t.stop_broker_id for t in others}
    for i in bad:
        r.b._cancel_now(r.b.orders[i])
    r.fault = lambda k, key: 504 if k == "id" and key in bad else None

    def rest() -> None:
        while r.budget.used() < busy:
            r.budget.take()

    r.clock.on_sleep.append(rest)
    _run(r, 90)
    low, bare, sold = [99], [0.0], [None]
    a, last = r.clock(), [r.clock()]

    def look() -> None:
        now = r.clock()
        low[0] = min(low[0], r.budget._w["protect"].free(now.timestamp()))
        for x in r.b.working(A):
            if x.type == "limit":
                r.b.fill(x.id, str(x.limit))
        held, stop, sell, _ = r.books(A)
        if held == 0 and sold[0] is None:
            sold[0] = (now - a).total_seconds()
        if held > stop + sell:
            bare[0] += (now - last[0]).total_seconds()
        last[0] = now

    r.on_time.append(look)
    doc = r.ex("ABC", 2)
    if how == "kill3":
        r.kill(3)
    n0 = len(r.calls)
    while (r.clock() - a).total_seconds() < 240 and sold[0] is None:
        if how == "exit":
            r.submit(dict(doc))
        r.one_poll()
        r.one_poll()
    codes = [n[1] for t in r.oms.trades.values() if t.symbol == A for n in t.notes][2:]
    ids = sum(1 for c in r.calls[n0:] if c[1] == "id" and c[2] in bad)
    print(f"\nC1 {how} busy={busy} stuck={stuck}: sold after {sold[0]}, bare {bare[0]:.1f}, protective free at least {low[0]}, stuck lookups {ids}, notes {len(codes)} {sorted(set(codes))}")


@pytest.mark.parametrize("busy", [0, 97, 100])
def test_c2_list_reads_and_the_stops_of_three_trades(tmp_path: Path, busy: int) -> None:
    """three entries no lookup answers for fill together, the routine window full: every stop out?"""
    r = _ready(tmp_path)
    ts = [r.enter(s, qty=1, fill=False, ttl=600) for s in ("ABC", "DEF", "GHI")]
    r.fault = DEAD("id", "cid")

    def rest() -> None:
        while r.budget.used() < busy:
            r.budget.take()

    r.clock.on_sleep.append(rest)
    _run(r, 60)
    for t in ts:
        r.b.fill(t.entry_cid, "2.00")
    took = _run(r, 300, lambda: all(_covered(r, occ(s)) for s in ("ABC", "DEF", "GHI")))
    print(f"\nC2 busy={busy}: all three under a stop after {took}", [r.books(occ(s)) for s in ("ABC", "DEF", "GHI")])


# ---- 4. how long without a stop, by cause ------------------------------------------------------------------------
CAUSES: dict[str, Any] = {
    "id lookups dead": DEAD("id"), "cid lookups dead": DEAD("cid"), "both dead": DEAD("id", "cid"),
    "both + open list dead": DEAD("id", "cid", "open"), "both 403": lambda k, key: 403 if k in ("id", "cid") else None,
    "both 429": lambda k, key: 429 if k in ("id", "cid") else None,
    "id 404": lambda k, key: 404 if k == "id" else None,
}


@pytest.mark.parametrize("cause", list(CAUSES))
@pytest.mark.parametrize("what", ["entry fills", "entry part fills", "stop move", "exit, sell not taken", "stop ended"])
def test_d1_seconds_without_a_stop(tmp_path: Path, cause: str, what: str) -> None:
    r = _ready(tmp_path)
    r.fault = lambda k, key: None
    t = r.enter(qty=2, fill=not what.startswith("entry"), ttl=600)
    r.one_poll()
    r.fault = CAUSES[cause]
    if what == "entry fills":
        r.b.fill(t.entry_cid, "2.00")
    elif what == "entry part fills":
        r.b.fill(t.entry_cid, "2.00", 1)
    elif what == "stop move":
        r.submit(r.intent("protect", engine="options_clone", symbol="ABC", option=True, occ=A, qty=2, limit=None,
                          stop=1.7, reason="TRAIL"))
    elif what == "stop ended":
        r.b._cancel_now(r.b.orders[t.stop_broker_id])
    elif what.startswith("exit"):
        r.submit(r.ex("ABC", 2))
    bare, a, worst = 0.0, r.clock(), 0.0
    while (r.clock() - a).total_seconds() < 400:
        b0 = r.clock()
        r.one_poll()
        held, stop, sell, _ = r.books(A)
        if held and stop + sell < held:
            bare += (r.clock() - b0).total_seconds()
            worst = max(worst, bare)
        else:
            bare = 0.0
    print(f"\nD1 {what} | {cause}: longest {round(worst)} s, end {r.books(A)}")


# ---- 2. the list ---------------------------------------------------------------------------------------------------
def test_e1_rows_that_are_not_it(tmp_path: Path) -> None:
    """an id that begins as ours, ours as its beginning, the same terms under no id; then ours twice"""
    from dataclasses import replace
    r = _ready(tmp_path)
    t = r.enter(qty=2, fill=False, ttl=600)
    r.b.fill(t.entry_cid, "2.00")
    r.fault = DEAD("id", "cid")
    real = r.real.orders_since
    forms: list[Any] = [lambda c: c + "0", lambda c: c[:-1], lambda c: c.upper(), lambda c: "", lambda c: c[:-2] + "e1"]

    def other(*a: Any, **kw: Any) -> Any:
        return [replace(o, client_order_id=f(o.client_order_id), id=f"x{i}") for o in real(*a, **kw) for i, f in enumerate(forms)]

    r.real.orders_since = other  # type: ignore[method-assign]
    _run(r, 120)
    held = t.held
    r.real.orders_since = lambda *a, **kw: real(*a, **kw) * 2  # type: ignore[method-assign]
    took = _run(r, 120, lambda: _covered(r))
    _say(f"E1 not ours booked {held}; ours twice: stop after {took}", r)


def test_e2_a_stale_list_after_the_cancel(tmp_path: Path) -> None:
    """the list goes back: it says filled 2, then new 0, then filled 1; nothing is unbooked or booked twice"""
    from dataclasses import replace
    r = _ready(tmp_path)
    t = r.enter(qty=2, fill=False, ttl=600)
    r.b.fill(t.entry_cid, "2.00")
    r.fault = DEAD("id", "cid")
    _run(r, 60, lambda: _covered(r))
    row = r.b.view(r.b.rec(t.entry_cid))
    leg = r.outbox.legs[t.entry_cid]
    for x in (replace(row, status="new", filled_qty=0), replace(row, status="partially_filled", filled_qty=1), row):
        if hasattr(r.oms.s, "from_list"):
            r.oms.s.from_list(leg, [x])
        r.one_poll()
    _say("E2", r, leg.state, leg.filled_qty)


@pytest.mark.parametrize("midnight", [False, True])
def test_e3_found_after_the_close_or_the_next_day(tmp_path: Path, midnight: bool) -> None:
    from quantdesk_core.clock import ET
    r = _ready(tmp_path, now=dt.datetime(2026, 12, 1, 15, 30, tzinfo=ET))
    t = r.enter(qty=2, fill=False, ttl=60)
    r.fault = DEAD("id", "cid", "list")
    r.b.fill(t.entry_cid, "2.00")
    _run(r, 60)
    r.clock.t += dt.timedelta(hours=18 if midnight else 0, minutes=20)
    r.fault = DEAD("id", "cid")
    took = _run(r, 400, lambda: _covered(r) or r.books(A)[2] > 0)
    _say(f"E3 midnight={midnight} now {r.clock():%d %H:%M}: stop or sell after {took}", r)


# ---- 4b. the lookups go right after a cancel or a sell went out ----------------------------------------------------
@pytest.mark.parametrize("what", ["exit", "flatten", "part", "move", "kill3"])
@pytest.mark.parametrize("kinds", [("id",), ("id", "cid")])
def test_f1_lookups_go_after_the_cancel(tmp_path: Path, what: str, kinds: Any) -> None:
    r = _ready(tmp_path)
    r.enter("ABC", qty=2)
    asked = [False]

    def f(k: str, key: str) -> Any:
        if k == "cancel":
            asked[0] = True
        return 504 if asked[0] and k in kinds else None

    r.fault = f
    if what == "kill3":
        r.kill(3)
    elif what == "move":
        r.submit(r.intent("protect", engine="options_clone", symbol="ABC", option=True, occ=A, qty=2, limit=None,
                          stop=1.7, reason="TRAIL"))
    else:
        r.submit(r.ex("ABC", 1 if what == "part" else 2, "flatten" if what == "flatten" else "exit"))
    took = _run(r, 400, lambda: r.books(A)[1] + r.books(A)[2] >= r.books(A)[0])
    print(f"\nF1 {what} dead={kinds}: stop or sell again after {took}, {r.books(A)}", sorted({p for p in r.pages if "_T" not in p}))


@pytest.mark.parametrize("lost", [1, 2, 3])
def test_f2_one_or_two_lost_confirmations(tmp_path: Path, lost: int) -> None:
    """only the first `lost` lookups after the cancel are lost: how long until the sell is out"""
    r = _ready(tmp_path)
    r.enter("ABC", qty=2)
    st = [False, lost]

    def f(k: str, key: str) -> Any:
        if k == "cancel":
            st[0] = True
        if st[0] and k == "id" and st[1] > 0:
            st[1] -= 1
            return "before"
        return None

    r.fault = f
    a, doc = r.clock(), r.ex("ABC", 2)
    n = [None]

    def look() -> None:
        if n[0] is None and r.books(A)[2]:
            n[0] = (r.clock() - a).total_seconds()

    r.on_time.append(look)
    while n[0] is None and (r.clock() - a).total_seconds() < 120:
        r.submit(dict(doc))
        look()
        if n[0] is None:
            r.one_poll()
            r.one_poll()
    print(f"\nF2 {lost} lookups lost: the sell is out after {n[0]}")


# ---- 5. two stops beside each other (a lost sell of a part) ---------------------------------------------------------
def _two_stops(tmp_path: Path, qty: int = 3, part: int = 1) -> NetRig:
    """the process died as it sent the sell of a part; the sell never arrived; a second stop rests for its lots"""
    r = _ready(tmp_path)
    r.enter("ABC", qty=qty)
    real = r._place

    def dies(body: Any) -> Any:
        if body["side"] == "sell" and body["type"] == "limit":
            r._place = real  # type: ignore[method-assign]
            raise Died
        return real(body)

    r._place = dies  # type: ignore[method-assign]
    with pytest.raises(Died):
        r.submit(r.ex("ABC", part))
    r.restart()
    _run(r, 400, lambda: _covered(r))
    return r


@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("fault", ["none", "extra 404", "list cut short", "list without the newest", "extra id dead", "both ids dead", "extra fills as the sell goes"])
@pytest.mark.parametrize("how", ["exit", "kill3", "part"])
def test_g1_selling_a_trade_with_two_stops(tmp_path: Path, fault: str, how: str, lax: bool) -> None:
    r = _two_stops(tmp_path)
    _run(r, 10)  # both stops have been in the open list for some polls
    stops = r.b.resting_stops(A)
    first = [x.qty for x in stops]
    r.lax = lax
    t = next(iter(r.oms.trades.values()))
    extra = next((x.id for x in stops if x.id != t.stop_broker_id), "none")
    f = {"extra 404": lambda k, key: 404 if k == "id" and key == extra else None,
         "list cut short": lambda k, key: "short" if k == "open" else None,
         "list without the newest": lambda k, key: "no_newest" if k == "open" else None,
         "extra id dead": lambda k, key: 504 if k == "id" and key == extra else None,
         "both ids dead": DEAD("id")}.get(fault, lambda k, key: None)
    r.fault = f
    if fault.startswith("extra fills"):
        def g(k: str, key: str) -> Any:
            if k == "place" and extra in r.b.orders and r.b.orders[extra].status == "new":
                r.b.fill(extra, "1.5")
            return None
        r.fault = g
    over, bare, sold, worst = [], 0.0, None, 0.0
    a, last = r.clock(), [r.clock()]

    def look() -> None:
        held, stop, sell, _ = r.books(A)
        if stop + sell > held and (not over or over[-1] != (held, stop, sell)):
            over.append((held, stop, sell))

    r.on_time.append(look)
    if how == "kill3":
        r.kill(3)
    while (r.clock() - a).total_seconds() < 120:
        if how != "kill3":
            r.submit(r.ex("ABC", 2 if how == "part" else 3))
        look()
        for x in r.b.working(A):
            if x.type == "limit" and r.b.held_qty(A) >= x.qty - x.filled:
                r.b.fill(x.id, str(x.limit))
        look()
        r.one_poll()
        look()
        held, stop, sell, _ = r.books(A)
        if held == 0 and sold is None:
            sold = (r.clock() - a).total_seconds()
        bare = bare + 2 if held > stop + sell else 0.0
        worst = max(worst, bare)
    print(f"\nG1 {how} | {fault} | lax={lax}: stops at first {first}, flat after {sold}, over {over[:4]}, tries {[x[2:] for x in r.oversell_tries][:4]}, bare {worst}, end {r.books(A)}, book {t.held if t.trade_id not in r.oms.trades else r.oms.trades[t.trade_id].held}")
