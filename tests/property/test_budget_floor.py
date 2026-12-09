"""Hypothesis on the call budget (P-BUD): whatever the window sizes, the floor and the calls asked for, in whatever
order, routine lookups never hold more of the protective window than lies above the floor, so the floor's worth of
protective calls is always there for protective calls and their own (priority) lookups to take; and no routine
lookup goes out in a cool-down."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from quantdesk_execution.broker.budget import SEND_RESERVE, BudgetExhausted, RateBudget

calls = st.lists(
    st.tuples(
        st.sampled_from(["routine", "lookup", "lookup", "relay", "protect", "priority"]),
        st.floats(0, 20, allow_nan=False),
    ),
    max_size=200,
)


@given(calls, st.integers(0, 8), st.integers(0, 8), st.integers(0, 10), st.booleans())
def test_lookups_never_leave_fewer_protective_calls_than_the_floor(
    asked: list[tuple[str, float]], routine: int, protective: int, floor: int, cool: bool
) -> None:
    now = [0.0]
    bud = RateBudget(routine=routine, protective=protective, monotonic=lambda: now[0], send_floor=floor)
    if cool:
        bud.cool_down(30)
    lent: list[float] = []  # when a lookup took a protective call

    def held_by_lookups() -> int:
        return len([t for t in lent if t > now[0] - 60.0])

    for pool, dt_s in asked:
        now[0] += dt_s
        before = bud.used("protect")
        try:
            bud.take(pool)  # type: ignore[arg-type]
        except BudgetExhausted:
            continue
        if pool == "lookup" and bud.used("protect") > before:
            lent.append(now[0])
        if pool in ("lookup", "priority") and bud.used("protect") > before:
            assert protective - before > SEND_RESERVE  # a read-back never takes one of the last two
        assert pool != "lookup" or not cool or now[0] >= 30.0  # refused for the whole cool-down
        assert pool not in ("routine", "relay") or bud.used("protect") == before  # these never touch the window
        assert held_by_lookups() <= max(protective - floor, 0)
    # from here protective calls go out until the window itself is full: all of it that is
    # free, which is at least the floor less what those calls themselves already hold (more when the routine window
    # has room to lend)
    free = protective - bud.used("protect")
    assert free >= min(floor, protective) - (bud.used("protect") - held_by_lookups())
    took = 0
    while True:
        try:
            bud.take("protect")
            took += 1
        except BudgetExhausted:
            break
    assert took >= free and bud.used("protect") == protective
