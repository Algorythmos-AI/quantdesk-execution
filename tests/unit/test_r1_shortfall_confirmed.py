"""R1, nothing loosened for POSITION_SHORTFALL: the same trade short of its position at two views in a row is still
confirmed, paged and disarmed, whatever other symbols show at those views.

`test_r1_confirm_by_symbol.py` pins that a shortfall on one trade and then on another is not confirmed. This file pins
the other half for that code, as `test_r1_short_by_symbol.py` does for SHORT_POSITION: the per-symbol rule did not
turn a real shortfall into one that is never confirmed.
"""

from __future__ import annotations

from pathlib import Path

from doubles.rig import Rig


def _two_open(tmp_path: Path) -> tuple[Rig, dict[str, int]]:
    r = Rig(tmp_path)
    r.arm()
    r.entered(symbol="ABC")
    r.clock.sleep(1)  # a later decision: a new intent id
    r.entered(symbol="DEF")
    assert r.gw.armed() and r.gw.reconcile_clean
    return r, {sym: r.b.pos[sym][0] for sym in ("ABC", "DEF")}


def _confirmed(r: Rig) -> None:
    assert "POSITION_SHORTFALL" in r.gw.reconcile_codes and not r.gw.reconcile_clean
    assert "POSITION_SHORTFALL" in r.pages and "DISARMED_RECONCILE_MISMATCH" in r.pages
    assert not r.gw.armed() and "RECONCILE_MISMATCH" in r.gw.disarmed


def test_r1_a_shortfall_on_the_same_trade_at_two_polls_in_a_row_is_confirmed(tmp_path: Path) -> None:
    r, _ = _two_open(tmp_path)
    r.b.pos["ABC"][0] = 0  # the read shows nothing of ABC
    r.gw.poll()
    assert r.gw.armed() and r.gw.reconcile_codes == ["POSITION_SHORTFALL_UNCONFIRMED"]
    assert not r.gw.reconcile_clean and "POSITION_SHORTFALL" not in r.pages
    r.gw.poll()  # and still nothing: not a lag
    _confirmed(r)


def test_r1_a_shortfall_that_stays_on_one_trade_is_confirmed_while_another_trade_lags_once(tmp_path: Path) -> None:
    """A second symbol coming into the finding at the second view does not reset the first: each symbol is counted
    on its own."""
    r, _ = _two_open(tmp_path)
    r.b.pos["ABC"][0] = 0
    r.gw.poll()
    assert r.gw.armed() and r.gw.reconcile_codes == ["POSITION_SHORTFALL_UNCONFIRMED"]
    r.b.pos["DEF"][0] = 0  # DEF is seen short for the first time; ABC for the second
    r.gw.poll()
    _confirmed(r)
