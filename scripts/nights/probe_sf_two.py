"""Two trades of ours in one contract, by two engines."""
from probe_sf_lib import *


def test_two(tmp_path, monkeypatch):
    h = H(tmp_path, monkeypatch, engines=("gap_hunter", "other_engine"))
    h.opened()
    res = h.r.submit(h.r.intent(engine="other_engine", qty=5, limit=20.0, stop=19.0))
    print("SECOND ENGINE SAME STOCK", res.status, res.codes)
