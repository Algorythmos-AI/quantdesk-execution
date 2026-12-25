"""How long after the broker answers again does a stop or a kill still wait for a read that was refused?"""
import datetime as dt

import pytest

from unit.test_own_stop_after_restart import SYM, World, _by, _held_by_a_refused_read, _refuses, polls


@pytest.mark.parametrize("refused_s", [20, 44, 60])
@pytest.mark.parametrize("need", ["stop", "kill3"])
def test_after_the_answers_come_back(tmp_path, monkeypatch, refused_s, need):
    w = World(tmp_path, monkeypatch)
    r = w.r
    r.arm()
    _, t = r.entered()
    assert r.submit(r.intent("protect", stop=19.5, reason="TRAIL")).status == "accepted"
    (stop,) = r.b.resting_stops(SYM)
    refused = {stop.id}
    asked = _refuses(r, refused)
    r.b._cancel_now(stop)
    start = r.clock()
    if need == "kill3":
        w.market_takes_every_sell()
        polls(r, 2)
        r.kill(3)
    while (r.clock() - start).total_seconds() < refused_s:
        polls(r, 1)
    refused.clear()
    back = r.clock()
    done = lambda: t.state == "closed" if need == "kill3" else bool(r.b.resting_stops(SYM))
    while not done() and (r.clock() - back).total_seconds() < 90:
        polls(r, 1)
    print(f"\n## {need} refused {refused_s} s: done {done()} {(r.clock() - back).total_seconds()} s after the answers are back;",
          f"without a stop {(r.clock() - start).total_seconds()} s; reads refused {len(asked)}; pages {list(dict.fromkeys(r.pages))}")
    if need == "kill3":
        print("  NOTES", [n[1:] for n in t.notes][-14:], t.state, t.held)
        print("  ORDERS", [(o.type, o.qty, o.status) for o in r.b.orders.values() if o.side == "sell"], "bookings", w.sold())


@pytest.mark.parametrize("after", [2, 14, 30])
def test_kill3_on_a_held_trade(tmp_path, monkeypatch, after):
    r, refused, asked = _held_by_a_refused_read(tmp_path, monkeypatch, [SYM])
    polls(r, 20)
    r.fill_sells_when_sleeping(SYM)
    n = len(asked)
    while len(asked) == n:
        polls(r, 1)
    r.kill(3)
    polls(r, after // 2)
    refused.clear()
    back = r.clock()
    t = _by(r, SYM)
    while t.state != "closed" and (r.clock() - back).total_seconds() < 90:
        polls(r, 1)
    print(f"\n## held, kill 3, answers back {after} s after a refused read: {t.state} {(r.clock() - back).total_seconds()} s later")
