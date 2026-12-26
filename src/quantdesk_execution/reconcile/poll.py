# Ported from trading-lab-research@96b66c09 src/wt/oms/manager.py (reconcile) + src/wt/oms/options.py (reconcile); changes: buys and sells vs the outbox, OTO legs by group id, unknowns never adopted (C5).
"""Reconciliation at arming and on every poll: the broker's positions and open orders against the outbox and trades.

Findings (each a reason code; any of them makes the view UNCLEAN, which turns entries off until the owner looks):

  UNKNOWN_POSITION        a position no trade holds, or more than the trades hold. Never adopted, never sold (C5).
  POSITION_SHORTFALL      the account holds less than the trades' own fills (a lot taken by hand, or a lag).
  SHORT_POSITION          a short: this account must never be short.
  UNKNOWN_ORDER           a working order that is neither ours (id prefix) nor an OTO leg of ours (group id).
  STRAY_ORDER_CANCELLED   one of OUR working orders the outbox does not know: a buy is cancelled at once.
  EXCESS_SELLS_CANCELLED  our resting sells exceed the position (they could open a short): the newest are cancelled.
  UNKNOWN_LEG_EVIDENCE    an order carrying one of our client ids that differs from what the outbox sent (H3).

Late evidence: an order with our client id seen here is applied to its leg (a fill after ABSENT is booked once, C1).
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass, field

from quantdesk_core.ids import is_ours

from quantdesk_execution.broker import statuses
from quantdesk_execution.broker.budget import RESIZE_CALLS
from quantdesk_execution.oms.manager import OMS
from quantdesk_execution.types import BrokerOrder, Position


@dataclass
class Report:
    codes: list[str] = field(default_factory=list)
    cancelled: list[str] = field(default_factory=list)
    excess: set[str] = field(default_factory=set)
    # R1: each position finding with the symbol it was made on, (code, symbol). `codes` says only that the view
    # held one; the gateway's two-read rule needs to know whether the previous view showed it on the same symbol
    position_findings: set[tuple[str, str]] = field(default_factory=set)

    @property
    def clean(self) -> bool:
        return not any(c in BLOCKING for c in self.codes)


BLOCKING = frozenset(
    {"UNKNOWN_POSITION", "POSITION_SHORTFALL", "SHORT_POSITION", "UNKNOWN_ORDER", "UNKNOWN_LEG_EVIDENCE"}
)


def reconcile(
    oms: OMS,
    positions: Mapping[str, Position],
    open_orders: list[BrokerOrder],
    confirmed_excess: set[str] | None = None,
    deliveries: Mapping[str, int] | None = None,
) -> Report:
    """`confirmed_excess`: the symbols whose excess sells the previous poll saw. Only those are cancelled now (E4);
    the others are reported in `Report.excess` for the next poll. None (a direct call) cancels at once."""
    rep = Report()
    ob = oms.s.ob
    trades = [t for t in oms.trades.values() if t.active]
    groups = {t.group_id for t in oms.trades.values() if t.group_id} | {
        x.group_id for x in ob.legs.values() if x.group_id
    }
    leg_ids = {t.stop_broker_id for t in oms.trades.values() if t.stop_broker_id}

    # orders
    for o in open_orders:
        if not statuses.can_fill(o.status):
            continue
        ours = is_ours(o.client_order_id) or (o.group_id is not None and o.group_id in groups) or o.id in leg_ids
        if not ours:
            rep.codes.append("UNKNOWN_ORDER")
            continue
        leg = ob.legs.get(o.client_order_id)
        if leg is not None:
            if not leg.request.same_terms(o):
                rep.codes.append("UNKNOWN_LEG_EVIDENCE")
                continue
            ob.evidence(leg.cid, o, "RECONCILE")
            t_of = oms.trades.get(leg.intent_id)
            if o.side == "buy" and (leg.state.value == "refused" or (t_of is not None and t_of.state == "aborted")):
                # E5: a working order of an entry the gateway believed refused or aborted: never left to fill
                if oms.s.cancel(o.id):
                    rep.cancelled.append(o.id)
                rep.codes.append("STRAY_ORDER_CANCELLED")
            continue
        if is_ours(o.client_order_id) and o.side == "buy":
            if oms.s.cancel(o.id):
                rep.cancelled.append(o.id)
            rep.codes.append("STRAY_ORDER_CANCELLED")

    # positions
    held: dict[str, int] = {}
    delivered = dict(deliveries or {})  # what no trade holds yet: a delivery the gateway's trade holds counts once
    for t in trades:
        if t.held:
            held[t.symbol] = held.get(t.symbol, 0) + t.held
            if t.engine == "execution":
                delivered[t.symbol] = delivered.get(t.symbol, 0) - t.held
    for sym, p in positions.items():
        if p.qty < 0:
            rep.codes.append("SHORT_POSITION")
            rep.position_findings.add(("SHORT_POSITION", sym))
        elif p.qty > held.get(sym, 0) + max(delivered.get(sym, 0), 0):
            rep.codes.append("UNKNOWN_POSITION")
            rep.position_findings.add(("UNKNOWN_POSITION", sym))
    for sym, q in held.items():
        got = positions.get(sym)
        if got is None or got.qty < q:
            rep.codes.append("POSITION_SHORTFALL")
            rep.position_findings.add(("POSITION_SHORTFALL", sym))

    # excess sells: ours resting beyond the position could open a short
    for sym in {o.symbol for o in open_orders}:
        pos = positions.get(sym)
        have = max(pos.qty, 0) if pos is not None else 0
        sells = sorted(
            (
                o
                for o in open_orders
                if o.symbol == sym
                and o.side == "sell"
                and statuses.can_fill(o.status)
                and o.id not in oms.s.gone
                and (is_ours(o.client_order_id) or o.id in leg_ids or (o.group_id or "") in groups)
                and o.status != "held"
            ),
            key=lambda o: o.submitted_at.isoformat() if o.submitted_at else "",
        )
        resting = sum(o.remaining for o in sells)
        if resting > have:
            rep.excess.add(sym)
        if confirmed_excess is not None and sym not in confirmed_excess:
            continue  # seen once: a lagging position read is not a reason to cancel a stop (E4)
        if resting <= have:
            continue
        # E4 (re-review): two polls saw it; before cancelling anything, one fresh positions read and one fresh
        # open-orders read must still show the excess
        try:
            fresh_pos = oms.s.b.position(sym)
            fresh_ids = {x.id for x in oms.s.b.open_orders() if x.symbol == sym and statuses.can_fill(x.status)}
        except Exception:  # noqa: BLE001, S112 — a fresh view that cannot be read cancels nothing
            continue
        have = max(fresh_pos.qty, 0) if fresh_pos is not None else 0
        sells = [o for o in sells if o.id in fresh_ids]
        resting = sum(o.remaining for o in sells)
        live_groups = {  # the group of an entry still working at the broker
            leg.group_id for leg in ob.legs.values() if leg.kind == "entry" and leg.group_id and not leg.terminal
        }
        for o in reversed(sells):
            if resting <= have:
                break
            if o.group_id and o.group_id in live_groups:
                continue  # never the OTO leg of a live entry: its own trade's fills are the truth
            owner = oms.stop_owner(o.id)
            if owner in oms.unread:
                continue  # its stop stays as it is until the broker's order list has been read (`OMS.find_lost`)
            had = oms.s.holding(owner) if owner is not None else 0
            if owner is not None and not oms.s.reserve(owner, RESIZE_CALLS):
                continue  # P-BUD: a trade's stop is cancelled only with the calls that rest it again held
            with oms.s.spending(owner, RESIZE_CALLS) if owner is not None else nullcontext():
                sent = oms.s.cancel(o.id)  # a trade's stop: with the first of the calls the trade holds
            if sent:
                rep.cancelled.append(o.id)
                resting -= o.remaining
                rep.codes.append("EXCESS_SELLS_CANCELLED")
            elif owner is not None and not had and o.id not in oms.s.cancel_asked:
                oms.s.release(owner)  # no cancel went out: the stop rests on, and what was held goes back
    rep.codes = list(dict.fromkeys(rep.codes))
    return rep
