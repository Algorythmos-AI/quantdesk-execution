"""R1, the bound on a finding that moves or comes and goes: its fifth finding view confirms it.

The per-symbol rule (`test_r1_confirm_by_symbol.py`) left one hole. A finding that is on symbol A at one view and on
symbol B at the next is never "the same symbol at two views in a row", so it was never confirmed: entries stayed off
for the whole session and nobody was paged. Before the per-symbol rule the second view confirmed it.

The bound (`R1_VIEWS_IN_A_ROW`, 5): the fifth reconciled view that holds a position finding, on any symbol,
confirmed or not, confirms the findings of that view exactly as a same-symbol finding at two views is confirmed: the
same codes, the same page, the same disarm.

G-1: a view with no position finding does NOT start the count again. A, B, clean, repeated, went unconfirmed and
unpaged for ever when it did, with entries accepted at the clean views: weaker than before the per-symbol rule. The
count of finding views starts again only after five views in a row with no position finding. A poll with no view
neither counts nor starts anything again, as for the two-view rule.

What stays, by design: two DIFFERENT symbols showing a finding for one view each are not confirmed at once.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from doubles.rig import Rig
from quantdesk_execution import gateway
from quantdesk_execution.types import AssetClass

A, B, C = "XYZ", "QQQ", "RST"  # symbols no trade of ours holds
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


def _seen_only(r: Rig, code: str = CODE) -> None:
    """Listed, entries off, and nothing paged, confirmed or disarmed."""
    assert r.gw.reconcile_codes == [f"{code}_UNCONFIRMED"] and not r.gw.reconcile_clean
    assert r.gw.armed() and code not in r.pages and "DISARMED_RECONCILE_MISMATCH" not in r.pages


def _clean(r: Rig) -> None:
    assert r.gw.reconcile_clean and r.gw.reconcile_codes == [] and r.gw.armed()
    assert CODE not in r.pages and "DISARMED_RECONCILE_MISMATCH" not in r.pages


def _walk(r: Rig, views: list[str]) -> int | None:
    """Take these views in turn (a symbol, or "-" for a view with no finding) for as long as nothing is confirmed:
    each finding view is then listed only and each clean view is clean. The number (from 1) of the view that
    confirmed, or None."""
    for n, v in enumerate(views, 1):
        _view(r, *([] if v == "-" else [v]))
        if not r.gw.armed():
            _confirmed(r)
            return n
        if v == "-":
            _clean(r)
        else:
            _seen_only(r)
    return None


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


# ---- G-1: a clean view does not start the count again --------------------------------------------------------------
@pytest.mark.parametrize(
    ("views", "confirmed_at"),
    [
        ([A, B, "-"] * 4, 7),  # finding views 1 2 . 3 4 . 5
        ([A, B, A, B, "-"] * 20, 6),  # 1 2 3 4 . 5
        ([A, "-"] * 6, 9),  # 1 . 2 . 3 . 4 . 5
    ],
    ids=["A_B_clean_repeated", "A_B_A_B_clean_twenty_times", "A_clean_repeated"],
)
def test_r1_a_finding_that_comes_and_goes_is_confirmed_at_its_fifth_finding_view(
    tmp_path: Path, views: list[str], confirmed_at: int
) -> None:
    """The reviewers' three patterns. With the count starting again at every clean view none of them was ever
    confirmed or paged, and an entry asked at a clean view was accepted."""
    r = _armed(tmp_path)
    assert [v != "-" for v in views[:confirmed_at]].count(True) == IN_A_ROW  # it IS the fifth finding view
    assert _walk(r, views[:confirmed_at]) == confirmed_at  # not earlier, and not later
    for v in views[confirmed_at:]:  # and it stays so for the rest of the pattern: nothing re-arms by itself
        _view(r, *([] if v == "-" else [v]))
        assert not r.gw.armed() and "RECONCILE_MISMATCH" in r.gw.disarmed
    assert [x for x in r.b.orders.values() if x.symbol in (A, B)] == []  # reported, never traded


def test_r1_four_finding_views_around_a_clean_one_are_not_confirmed_yet(tmp_path: Path) -> None:
    """A, B, clean, A, B: four finding views. Nothing is confirmed before the fifth."""
    r = _armed(tmp_path)
    assert _walk(r, [A, B, "-", A, B]) is None
    _view(r)
    _clean(r)  # and a clean view after them is clean: entries wait only while a finding is in the view


def test_r1_four_clean_views_in_a_row_do_not_start_the_count_again(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    assert _walk(r, [A, B, A, B, "-", "-", "-", "-"]) is None
    _view(r, A)  # the fifth finding view
    _confirmed(r)


def test_r1_five_clean_views_in_a_row_start_the_count_again(tmp_path: Path) -> None:
    r = _armed(tmp_path)
    assert _walk(r, [A, B, A, B] + ["-"] * IN_A_ROW + [A, B, A, B]) is None  # eight finding views, never five counted
    _view(r, A)  # the fifth since the count started again
    _confirmed(r)


def test_r1_clean_views_count_towards_the_restart_only_in_a_row(tmp_path: Path) -> None:
    """Five clean views with a finding view among them are not five in a row: the count goes on."""
    r = _armed(tmp_path)
    assert _walk(r, [A, "-", "-", "-", B, "-", "-", A, "-", "-", "-", "-", B]) is None  # four finding views
    _view(r, A)
    _confirmed(r)


# ---- G-4: what the count does at and after the view that confirms ---------------------------------------------------
def test_r1_the_count_does_not_start_again_once_it_has_confirmed(tmp_path: Path) -> None:
    """The sixth finding view is confirmed like the fifth: a finding that keeps moving stays confirmed, it does not
    go back to a first sighting."""
    r = _armed(tmp_path)
    assert _walk(r, [A, B, A, B, A]) == IN_A_ROW
    for sym in (B, A, B):
        _view(r, sym)
        assert r.gw.reconcile_codes == [CODE] and not r.gw.reconcile_clean  # confirmed, not `_UNCONFIRMED`
        assert not r.gw.armed()


def test_r1_the_fifth_view_confirms_its_own_findings_whatever_their_code(tmp_path: Path) -> None:
    """Four views of an unknown position that moves, then a short position seen for the first time on a third
    symbol: it is the fifth finding view, and what it holds is what is confirmed."""
    r = _armed(tmp_path)
    assert _walk(r, [A, B, A, B]) is None
    for sym in (A, B):
        r.b.pos.pop(sym, None)
    r.b.pos[C] = [-5, Decimal(10), AssetClass.STOCK]
    r.clock.sleep(1)
    r.gw.poll()
    r.b.pos.pop(C, None)
    assert r.gw.reconcile_codes == ["SHORT_POSITION"] and not r.gw.armed()
    assert "SHORT_POSITION" in r.pages and CODE not in r.pages and "DISARMED_RECONCILE_MISMATCH" in r.pages


def test_r1_the_same_symbol_under_another_code_is_a_first_sighting(tmp_path: Path) -> None:
    """Confirmation at two views is by code AND symbol: an unknown position on A and then a short position on A are
    two findings, each seen once."""
    r = _armed(tmp_path)
    _view(r, A)
    _seen_only(r)
    r.b.pos[A] = [-5, Decimal(10), AssetClass.STOCK]  # the same symbol, now short
    r.clock.sleep(1)
    r.gw.poll()
    r.b.pos.pop(A, None)
    _seen_only(r, "SHORT_POSITION")
    assert CODE not in r.pages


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
