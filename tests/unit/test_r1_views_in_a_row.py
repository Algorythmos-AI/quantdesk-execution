"""R1, the bound on a finding that moves: five reconciled views in a row with a position finding confirm it.

The per-symbol rule (`test_r1_confirm_by_symbol.py`) left one hole. A finding that is on symbol A at one view and on
symbol B at the next is never "the same symbol at two views in a row", so it was never confirmed: entries stayed off
for the whole session and nobody was paged. Before the per-symbol rule the second view confirmed it.

The bound: when `R1_VIEWS_IN_A_ROW` (5) reconciled views in a row each held at least one position finding, on any
symbol, confirmed or not, the findings of the fifth view are confirmed exactly as a same-symbol finding at two views
is: the same codes, the same page, the same disarm. A view with no position finding starts the count again. A poll
with no view neither counts nor starts it again, as for the two-view rule.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from doubles.rig import Rig
from quantdesk_execution import gateway
from quantdesk_execution.types import AssetClass

A, B = "XYZ", "QQQ"  # two symbols no trade of ours holds
CODE = "UNKNOWN_POSITION"
IN_A_ROW = 5


def _armed(tmp_path: Path) -> Rig:
    r = Rig(tmp_path)
    r.arm()
    assert r.gw.armed() and r.gw.reconcile_clean
    return r


def _view(r: Rig, *symbols: str, read: bool = True) -> None:
    """One poll whose positions read gives these symbols, held by no trade of ours, and no others (none: a clean
    view). With `read` false the broker read fails: a poll with no view."""
    for sym in (A, B):
        r.b.pos.pop(sym, None)
    for sym in symbols:
        r.b.pos[sym] = [5, Decimal(10), AssetClass.STOCK]
    if not read:
        r.b.fail_reads = 1
    seen = r.gw.last_view
    r.clock.sleep(1)
    r.gw.poll()
    assert (r.gw.last_view != seen) is read  # a view was taken, or it was not


def _seen_only(r: Rig) -> None:
    """Listed, entries off, and nothing paged, confirmed or disarmed."""
    assert r.gw.reconcile_codes == [f"{CODE}_UNCONFIRMED"] and not r.gw.reconcile_clean
    assert r.gw.armed() and CODE not in r.pages and "DISARMED_RECONCILE_MISMATCH" not in r.pages


def _confirmed(r: Rig) -> None:
    """Exactly what the same symbol at two views in a row gives."""
    assert CODE in r.gw.reconcile_codes and f"{CODE}_UNCONFIRMED" not in r.gw.reconcile_codes
    assert not r.gw.reconcile_clean
    assert CODE in r.pages and "DISARMED_RECONCILE_MISMATCH" in r.pages
    assert not r.gw.armed() and "RECONCILE_MISMATCH" in r.gw.disarmed


def test_r1_the_bound_is_five_views() -> None:
    assert getattr(gateway, "R1_VIEWS_IN_A_ROW", None) == IN_A_ROW


def test_r1_a_finding_that_moves_between_symbols_is_confirmed_at_the_fifth_view_in_a_row(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    for sym in (A, B, A, B):
        _view(r, sym)
        _seen_only(r)  # no symbol at two views in a row: four views confirm nothing
    _view(r, A)  # the fifth view in a row with a position finding
    _confirmed(r)
    assert [x for x in r.b.orders.values() if x.symbol in (A, B)] == []  # reported, never traded


def test_r1_a_clean_view_in_between_starts_the_count_again(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    for sym in (A, B):
        _view(r, sym)
        _seen_only(r)
    _view(r)  # nothing found
    assert r.gw.reconcile_clean and r.gw.reconcile_codes == [] and r.gw.armed()
    for sym in (A, B, A, B):  # views one to four of a new run: six findings in all, never five in a row
        _view(r, sym)
        _seen_only(r)
    _view(r, A)  # the fifth of the new run
    _confirmed(r)


def test_r1_a_poll_with_no_view_neither_counts_nor_starts_the_count_again(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    for sym in (A, B):
        _view(r, sym)
        _seen_only(r)
    for _ in range(4):  # four polls whose read fails: were they counted, the bound would be passed here
        _view(r, A, read=False)
        _seen_only(r)
    for sym in (A, B):  # views three and four
        _view(r, sym)
        _seen_only(r)
    _view(r, A)  # the fifth view: the failed polls did not start the count again either
    _confirmed(r)


def test_r1_the_same_symbol_at_two_views_is_still_confirmed_at_the_second(tmp_path: Path) -> None:
    """The bound adds a way to be confirmed and takes none away: wherever the count stands, the same symbol at two
    views in a row is confirmed at the second of them."""
    r = _armed(tmp_path)
    _view(r, A)
    _seen_only(r)
    _view(r, A)
    _confirmed(r)


def test_r1_the_same_symbol_twice_is_confirmed_before_the_bound_is_reached(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    for sym in (A, B):
        _view(r, sym)
        _seen_only(r)
    _view(r, B)  # the third view, and B's second in a row
    _confirmed(r)
