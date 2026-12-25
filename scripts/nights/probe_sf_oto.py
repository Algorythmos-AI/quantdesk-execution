"""B: a part fill of the entry's own (OTO) stop, then a new stop, then a restart with the trade file behind."""
import pytest
from probe_sf_lib import *

def _lead(h, how):
    t = h.opened()
    h.full = {"trade"}
    oto = h.r.b.resting_stops(SYM)[0]
    h.r.b.fill(oto.id, "18.99", qty=3)
    h.polls(1)
    assert t.held == 7
    if how == "raise":
        h.r.quotes.set(SYM, "19.99", "20.01")
        res = h.r.submit(h.r.intent("protect", stop=19.5, reason="TRAIL"))
    else:
        res = h.exit(19.98, 7)
    print(how, res)
    return t

@pytest.mark.parametrize("how", ["raise", "exit"])
@pytest.mark.parametrize("others", [0, 10])
@pytest.mark.parametrize("lax", [False, True])
@pytest.mark.parametrize("later_polls", [0, 5])
def test_oto(tmp_path, monkeypatch, how, others, lax, later_polls):
    h = H(tmp_path, monkeypatch, lax=lax)
    _lead(h, how)
    h.polls(later_polls)
    h.show("before restart")
    if others:
        h.r.b.pos[SYM][0] += others
    h.full = set()
    h.restart(120)
    h.polls(3)
    h.show("after restart, 3 polls")
    h.r.fill_sells_when_sleeping(SYM); h.r.fill_sells_when_sleeping(SYM, "market", "19.9")
    h.r.kill(3)
    h.polls(40)
    h.show(f"after kill 3 how={how} others={others} lax={lax}")
    print("  pages", sorted(set(h.r.pages)))
    d = list(h.ledger_of().values())[0]
    print("OTO", dict(how=how, others=others, lax=lax, later_polls=later_polls), "sold", d["sold"], "of", d["bought"], h.T().state)
    assert not h.viol and d["sold"] == d["bought"] and h.T().state == "closed", (h.viol, d, h.T().state)
