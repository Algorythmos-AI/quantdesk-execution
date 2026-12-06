"""Hypothesis on sizing (C6): the size never breaks any limit, whatever the numbers."""

from __future__ import annotations

from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from quantdesk_execution.risk.sizing import SizeInputs, loss_per_unit, size

money = st.decimals(min_value=0, max_value=1_000_000, places=2, allow_nan=False, allow_infinity=False)
price = st.decimals(min_value=Decimal("0.05"), max_value=2000, places=2, allow_nan=False, allow_infinity=False)


@given(
    st.integers(1, 100_000),
    price,
    st.decimals(min_value=Decimal("0.01"), max_value=Decimal("0.99"), places=2),
    st.booleans(),
    money,
    money,
    money,
    money,
    money,
)
def test_the_size_respects_every_limit(
    asked: int,
    px: Decimal,
    stop_frac: Decimal,
    option: bool,
    budget: Decimal,
    equity: Decimal,
    bp: Decimal,
    loss: Decimal,
    gross: Decimal,
) -> None:
    mult = 100 if option else 1
    s = SizeInputs(
        asked,
        px,
        (px * stop_frac).quantize(Decimal("0.01")) or Decimal("0.01"),
        mult,
        option,
        budget,
        equity,
        Decimal("0.25"),
        bp,
        loss,
        Decimal(2),
        gross,
    )
    out = size(s)
    q = out.qty
    assert 0 <= q <= asked
    notional = q * px * mult
    assert notional <= budget and notional <= bp and notional <= gross and notional <= equity * Decimal("0.25")
    lpu = loss_per_unit(s)
    if lpu > 0:
        assert q * lpu <= loss


@given(price, money, money)
def test_more_budget_never_means_a_smaller_size(px: Decimal, a: Decimal, b: Decimal) -> None:
    lo, hi = sorted((a, b))

    def mk(budget: Decimal) -> SizeInputs:
        big = Decimal(10**9)
        return SizeInputs(1000, px, px / 2, 1, False, budget, big, Decimal(1), big, big, Decimal(2), big)

    assert size(mk(lo)).qty <= size(mk(hi)).qty
