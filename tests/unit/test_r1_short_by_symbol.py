"""R1, the third position finding: a short position is confirmed for the symbol it was seen on, like the other two.

`test_r1_confirm_by_symbol.py` pins the rule for UNKNOWN_POSITION and POSITION_SHORTFALL. SHORT_POSITION goes through
the same two-read rule (`Gateway._reconcile`), so it is pinned here: nothing about it is loosened (one sighting turns
entries off at once; the same symbol at two views in a row pages and disarms), and the same code on another symbol at
the next view is a first sighting, not a confirmation.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from doubles.rig import Rig
from quantdesk_execution.types import AssetClass

A, B = "XYZ", "QQQ"  # two symbols no trade of ours holds


def _armed(tmp_path: Path) -> Rig:
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.armed() and r.gw.reconcile_clean
    return r


def _only_short(r: Rig, *symbols: str) -> None:
    """The broker's positions as the next read gives them: a short of five on each of these symbols, and no others."""
    for sym in (A, B):
        r.b.pos.pop(sym, None)
    for sym in symbols:
        r.b.pos[sym] = [-5, Decimal(10), AssetClass.STOCK]


def test_r1_a_short_position_on_one_symbol_then_on_another_is_not_confirmed(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    for sym in (A, B, A):  # A, then B, then A again: no symbol at two views in a row
        _only_short(r, sym)
        r.gw.poll()
        assert r.gw.positions[sym].qty == -5  # the view of this poll does show the short
        assert r.gw.reconcile_codes == ["SHORT_POSITION_UNCONFIRMED"]
        assert not r.gw.reconcile_clean  # never weakened: one sighting already refuses entries
        assert r.gw.armed() and "SHORT_POSITION" not in r.pages


def test_r1_a_short_position_on_the_same_symbol_at_two_polls_in_a_row_is_confirmed(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    _only_short(r, A)
    r.gw.poll()
    assert r.gw.armed() and r.gw.reconcile_codes == ["SHORT_POSITION_UNCONFIRMED"]
    r.gw.poll()
    assert "SHORT_POSITION" in r.gw.reconcile_codes and not r.gw.reconcile_clean
    assert "SHORT_POSITION" in r.pages and "DISARMED_RECONCILE_MISMATCH" in r.pages
    assert not r.gw.armed() and "RECONCILE_MISMATCH" in r.gw.disarmed
    assert [x for x in r.b.orders.values() if x.symbol in (A, B)] == []  # reported, never traded
