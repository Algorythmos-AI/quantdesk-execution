"""R1: a position finding is confirmed for the symbol it was made on, not for its reason code alone.

The rule (`Gateway._reconcile`): a position finding blocks "only when the previous poll saw it too: one position read
lagging a fill is not a mismatch" (the two-read rule). A finding is about one symbol's position. The same code on
symbol A at one poll and on symbol B at the next is two first sightings, each of which a lagging read explains; it is
not one mismatch seen twice. The sibling rule for excess sells (`confirmed_excess`, reconcile/poll.py) is already
kept by symbol.

Nothing here loosens the rule: a finding seen once still turns entries off at once (the view is not clean), and the
same finding on the same symbol at two polls in a row still pages and disarms.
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


def _only_unknown(r: Rig, *symbols: str) -> None:
    """The broker's positions as the next read gives them: these symbols, held by no trade of ours, and no others."""
    for sym in (A, B):
        r.b.pos.pop(sym, None)
    for sym in symbols:
        r.b.pos[sym] = [5, Decimal(10), AssetClass.STOCK]


def _seen_once(r: Rig, code: str) -> None:
    """A first sighting: entries are off at once, and nothing is paged, confirmed or disarmed."""
    assert r.gw.armed(), f"disarmed {sorted(r.gw.disarmed)} on a finding no symbol showed at two polls in a row"
    assert code not in r.pages
    assert r.gw.reconcile_codes == [f"{code}_UNCONFIRMED"]
    assert not r.gw.reconcile_clean  # never weakened: one sighting already refuses entries


def _confirmed(r: Rig, code: str) -> None:
    assert code in r.gw.reconcile_codes and not r.gw.reconcile_clean
    assert code in r.pages and "DISARMED_RECONCILE_MISMATCH" in r.pages
    assert not r.gw.armed() and "RECONCILE_MISMATCH" in r.gw.disarmed


# ---- (a) the same kind of finding on another symbol at the next poll is not a confirmation ---------------------
def test_r1_an_unknown_position_on_one_symbol_then_on_another_is_not_confirmed(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    _only_unknown(r, A)
    r.gw.poll()
    _seen_once(r, "UNKNOWN_POSITION")
    _only_unknown(r, B)  # A reads right again; B is seen for the first time
    r.gw.poll()
    _seen_once(r, "UNKNOWN_POSITION")


def test_r1_a_shortfall_on_one_trade_then_on_another_is_not_confirmed(tmp_path: Path) -> None:
    """The lagging read the rule was written for, twice over: two open trades, and the positions read lags once for
    each of them at consecutive polls. Neither symbol was short at two polls in a row."""
    r = _armed(tmp_path)
    r.entered(symbol="ABC")
    r.clock.sleep(1)  # a later decision: a new intent id
    r.entered(symbol="DEF")
    assert r.gw.armed() and r.gw.reconcile_clean
    held = {sym: r.b.pos[sym][0] for sym in ("ABC", "DEF")}

    r.b.pos["ABC"][0] = 0  # the read shows nothing of ABC yet
    r.gw.poll()
    _seen_once(r, "POSITION_SHORTFALL")
    r.b.pos["ABC"][0] = held["ABC"]
    r.b.pos["DEF"][0] = 0  # ABC reads right again; now DEF lags, once
    r.gw.poll()
    _seen_once(r, "POSITION_SHORTFALL")

    r.b.pos["DEF"][0] = held["DEF"]
    r.gw.poll()
    assert r.gw.reconcile_clean and r.gw.reconcile_codes == [] and r.gw.armed()
    # nothing was sold or cancelled for a lag: both stops rest and both trades are open
    assert [(x.symbol, x.type, x.status) for x in r.b.orders.values() if x.side == "sell"] == [
        ("ABC", "stop", "new"),
        ("DEF", "stop", "new"),
    ]
    assert [t.state for t in r.oms.active()] == ["open", "open"]


# ---- (b) the real rule: the same finding on the same symbol at two polls in a row is confirmed -----------------
def test_r1_the_same_finding_on_the_same_symbol_at_two_polls_in_a_row_is_confirmed(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    _only_unknown(r, A)
    r.gw.poll()
    _seen_once(r, "UNKNOWN_POSITION")
    r.gw.poll()  # A again
    _confirmed(r, "UNKNOWN_POSITION")


def test_r1_a_symbol_seen_twice_is_confirmed_whatever_else_the_second_poll_finds(tmp_path: Path) -> None:
    """A at both polls and B at the second only: A is confirmed. A second symbol never hides the first."""
    r = _armed(tmp_path)
    _only_unknown(r, A)
    r.gw.poll()
    _seen_once(r, "UNKNOWN_POSITION")
    _only_unknown(r, A, B)
    r.gw.poll()
    _confirmed(r, "UNKNOWN_POSITION")


# ---- (c) A, then B, then A: the previous poll did not see A, so the third poll does not confirm it --------------
def test_r1_a_finding_that_skips_a_poll_is_not_confirmed_by_its_return(tmp_path: Path) -> None:
    """The documented rule asks that "the previous poll saw it too". At the third poll the previous poll saw B, not
    A: A's two sightings are not consecutive, so nothing is confirmed. The rule still bites one poll later, when A
    is seen at two polls in a row."""
    r = _armed(tmp_path)
    _only_unknown(r, A)
    r.gw.poll()
    _seen_once(r, "UNKNOWN_POSITION")
    _only_unknown(r, B)
    r.gw.poll()
    _seen_once(r, "UNKNOWN_POSITION")
    _only_unknown(r, A)
    r.gw.poll()
    _seen_once(r, "UNKNOWN_POSITION")  # A at polls 1 and 3, B at poll 2: no symbol at two polls in a row
    r.gw.poll()  # A at polls 3 and 4
    _confirmed(r, "UNKNOWN_POSITION")
