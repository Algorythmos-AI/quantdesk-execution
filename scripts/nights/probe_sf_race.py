"""Healthy disk: the entry's own stop part-fills as it is being cancelled; the process dies at every event after it."""
import pytest
from probe_sf_lib import *


@pytest.mark.parametrize("how", ["raise", "exit"])
def test_race(tmp_path, how):
    bad, k = [], 1
    while k < 60:
        with pytest.MonkeyPatch.context() as mp:
            p = tmp_path / str(k); p.mkdir()
            h = H(p, mp)
            h.opened()
            h.r.b.pos[SYM][0] += 10
            h.r.quotes.set(SYM, "19.99", "20.01")
            real, st = h.r.b.cancel, {"on": True}
            def c(i, **kw):
                if st["on"]:
                    st["on"] = False
                    h.r.b.fill(i, "18.99", qty=3)
                return real(i, **kw)
            h.r.b.cancel = c
            h.k, hit = h.n + k, False
            try:
                h.r.submit(h.r.intent("protect", stop=19.5, reason="TRAIL")) if how == "raise" else h.exit(19.98)
                h.polls(1)
            except Died:
                hit = True
            h.k = None
            h.restart(125)
            h.polls(4)
            h.r.kill(3)
            h.r.fill_sells_when_sleeping(SYM); h.r.fill_sells_when_sleeping(SYM, "market", "19.8")
            h.polls(8); h.polls(14, 10.0)
            d = next(iter(h.ledger_of().values()))
            if h.viol or d["sold"] != d["bought"]:
                bad.append((k, getattr(h, "died_at", None), d["bought"], d["sold"], h.viol[:1]))
            if not hit:
                break
        k += 1
    print("RACE", how, "runs", k, "bad", bad[:8])
