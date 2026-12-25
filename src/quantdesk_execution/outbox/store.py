"""The outbox: the gateway's memory of every leg it sent, rebuilt from the journal on every start.

Order of records for one leg (each fsynced before the next step happens):

    sent              written BEFORE the HTTP request: a crash after it leaves a leg the restart must resolve
    broker_response   the broker's answer (or `TRANSPORT_UNKNOWN` when there was none, or it refused an entry: then
                      raw keeps the refusal)
    fill / partial_fill / cancel_requested / cancel_confirmed / rejected
    pending_unresolved   a lookup after an unknown outcome answered 404 (never "absent" on one 404, C1)
    resolved          settled: by broker evidence, or `ABSENT_AFTER_WINDOW` when the bounded window ran out

`replay` rebuilds every leg from those records. A leg whose last record is `sent` comes back UNKNOWN: the resolver
looks it up by id before anything else is sent for its intent.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from quantdesk_core.clock import parse_ts
from quantdesk_core.ids import CLIENT_ORDER_ID_RE, canonical_json

from quantdesk_execution.outbox.journal import Journal, JournalError, broker_raw, order_event
from quantdesk_execution.outbox.machine import LIVE, TERMINAL, UNRESOLVED, S, from_broker, merge, step
from quantdesk_execution.types import AssetClass, BrokerOrder, OrderRequest, StopLoss

LEG_KINDS = {"e": "entry", "p": "protect", "x": "exit", "f": "flatten"}


def request_json(kind: str, req: OrderRequest, requested_by: str | None = None) -> str:
    def s(x: Decimal | None) -> str | None:
        return None if x is None else str(x)

    return canonical_json(
        {
            "kind": kind,
            "requested_by": requested_by,
            "client_order_id": req.client_order_id,
            "symbol": req.symbol,
            "side": req.side,
            "qty": req.qty,
            "type": req.type,
            "tif": req.tif,
            "asset_class": str(req.asset_class),
            "position_intent": req.position_intent,  # what the broker body says, journaled as sent (R37)
            "limit_price": s(req.limit_price),
            "stop_price": s(req.stop_price),
            "stop_loss": None
            if req.stop_loss is None
            else {"stop_price": s(req.stop_loss.stop_price), "limit_price": s(req.stop_loss.limit_price)},
        }
    )


def request_from_json(raw: str) -> tuple[str, OrderRequest, str | None]:
    d = json.loads(raw)

    def dec(x: Any) -> Decimal | None:
        return None if x is None else Decimal(x)

    sl = d.get("stop_loss")
    stop_loss = None
    if sl is not None:
        sp = dec(sl["stop_price"])
        assert sp is not None
        stop_loss = StopLoss(sp, dec(sl["limit_price"]))
    return (
        str(d["kind"]),
        OrderRequest(
            client_order_id=d["client_order_id"],
            symbol=d["symbol"],
            side=d["side"],
            qty=int(d["qty"]),
            type=d["type"],
            tif=d["tif"],
            asset_class=AssetClass(d["asset_class"]),
            limit_price=dec(d["limit_price"]),
            stop_price=dec(d["stop_price"]),
            stop_loss=stop_loss,
        ),
        d.get("requested_by"),
    )


@dataclass
class Leg:
    cid: str
    intent_id: str
    engine: str
    kind: str
    request: OrderRequest
    sent_at: dt.datetime
    state: S = S.PLANNED
    acked_at: dt.datetime | None = None  # the broker's first answer to the send (the SLO order_ack_p95_ms)
    # the send and its answer straddle a restart: the gap is downtime, not broker latency, so it is never an ack time
    ack_unmeasured: bool = False
    broker_id: str | None = None
    filled_qty: int = 0
    avg_price: Decimal | None = None
    status: str | None = None
    group_id: str | None = None
    pending_since: dt.datetime | None = None
    lookups: int = 0
    reopened: bool = False
    reason: str = ""
    # the broker answered the send with a refusal (one of `REFUSED_BY_BROKER`). Journalled, unlike `reason`,
    # and read only by the end-of-day reconcile, which is another process: nothing the gateway sends depends on it
    broker_refused: bool = False
    requested_by: str | None = (
        None  # the intent that asked for this leg (an exit, flatten, protect); None: the trade's own
    )
    history: list[str] = field(default_factory=list)

    @property
    def unresolved(self) -> bool:
        return self.state in UNRESOLVED

    @property
    def live(self) -> bool:
        return self.state in LIVE

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL


def leg_seq(cid: str) -> int:
    """The number of a leg among its trade's of its kind, from its own client order id (`<trade>-<kind><n>`)."""
    return int(cid.rsplit("-", 1)[1][1:])


def _cid_parts(cid: str) -> tuple[str, str]:
    m = CLIENT_ORDER_ID_RE.fullmatch(cid)
    if m is None:
        raise ValueError("not a QuantDesk client order id")
    return m.group(1), LEG_KINDS[m.group(2)]


# the answers that say "not placed": a request that is wrong, a key or an order that is not allowed. No other 4xx
# does (a 409 or a 425 can speak of an order that is there), nor a timeout, a 429 or a 5xx
REFUSED_BY_BROKER = frozenset(f"BROKER_REJECTED_{status}" for status in (400, 401, 403, 422))

PROTECTION_EVENTS = frozenset({"protected", "protect_missing", "rerested"})


class Outbox:
    def __init__(self, journal: Journal, account_ref: str, now: Callable[[], dt.datetime]) -> None:
        self.j, self.account_ref, self.now = journal, account_ref, now
        self.legs: dict[str, Leg] = {}
        self.by_broker_id: dict[str, str] = {}
        self.on_replayed: Callable[[], None] = lambda: None  # told once the journal's legs are back (the OMS)

    # ---- writing ---------------------------------------------------------------------------------------------
    def _write(self, leg: Leg, event: str, *, must: bool = False, **kw: Any) -> None:
        doc = order_event(
            event,
            seq=self.j.seq,
            intent_id=leg.intent_id,
            engine=leg.engine,
            account_ref=self.account_ref,
            client_order_id=leg.cid,
            now=self.now(),
            **kw,
        )
        leg.history.append(event)
        try:
            self.j.append(doc)
        except JournalError:
            if must:
                raise

    def protection(
        self,
        event: str,
        intent_id: str,
        engine: str,
        *,
        order: BrokerOrder | None = None,
        client_order_id: str = "",
        broker_order_id: str = "",
        reason_code: str | None = None,
        filled: bool = False,
        keep_order: bool = False,
    ) -> bool:
        """H4 (design 19.0): `protected`, `protect_missing` or `rerested` for the trade `intent_id`, with the stop's
        ids, for the daily report. With `filled`, the `fill` or `partial_fill` of a broker-made child order (an OTO
        entry's stop leg), with the broker's order in `raw`: its client order id is the broker's, so the row has
        none and is the trade's by `intent_id` and `broker_order_id`. Evidence only: never replayed into a leg (`replay` passes them over), and a
        journal that cannot take it never stops the protective work that wrote it. An OTO leg's broker-made client
        order id is not ours: it is left out, and the leg is named by its broker id."""
        try:
            cid = order.client_order_id if order is not None else client_order_id
            self.j.append(
                order_event(
                    event,
                    seq=self.j.seq,
                    intent_id=intent_id,
                    engine=engine,
                    account_ref=self.account_ref,
                    client_order_id=cid if CLIENT_ORDER_ID_RE.fullmatch(cid or "") else None,
                    now=self.now(),
                    order=order,
                    broker_order_id=broker_order_id or None,
                    reason_code=reason_code,
                    raw=broker_raw(order) if filled or keep_order else None,
                    avg_price=float(order.filled_avg_price) if filled and order and order.filled_avg_price else None,
                )
            )
        except Exception:  # noqa: BLE001 — never into the protective step that wrote it
            # JournalError: the document waits in the journal's backlog (written when it recovers) and the journal's
            # own failure handling has disarmed. Anything else is a bug in this evidence, never a reason to stop.
            return False
        return True

    def sent(
        self,
        kind: str,
        intent_id: str,
        engine: str,
        req: OrderRequest,
        *,
        must_journal: bool,
        requested_by: str | None = None,
    ) -> Leg:
        """Record a leg before it is sent. With `must_journal` (entries) a journal failure raises and nothing is sent."""
        if req.client_order_id in self.legs:
            raise ValueError("a client order id is sent once")
        leg = Leg(req.client_order_id, intent_id, engine, kind, req, self.now(), requested_by=requested_by)
        leg.state = step(leg.state, S.SENT)
        self.legs[leg.cid] = leg
        try:
            self._write(leg, "sent", must=True, raw=request_json(kind, req, requested_by))
        except JournalError:
            if must_journal:
                del self.legs[leg.cid]
                raise
        return leg

    def adopt(self, kind: str, intent_id: str, engine: str, req: OrderRequest, o: BrokerOrder) -> Leg:
        """FF-1: a leg this gateway sent and no record has, from the broker's own order. It is journalled as any other
        (a journal that still takes nothing does not stop it), it was sent when the broker took it, and the time
        between that and now is no answer time of the broker's. A leg of ours that was refused gives its id up to it:
        the broker had this order under that id, and refused ours for it."""
        if (old := self.legs.get(req.client_order_id)) is not None and old.state is S.REFUSED:
            del self.legs[old.cid]
        leg = self.sent(kind, intent_id, engine, req, must_journal=False)
        leg.sent_at, leg.ack_unmeasured = o.submitted_at or leg.sent_at, True
        self.evidence(leg.cid, o, "ORDER_LIST")
        return leg

    def unknown(self, leg: Leg) -> None:
        leg.state = step(leg.state, S.UNKNOWN)
        leg.broker_refused = leg.reason in REFUSED_BY_BROKER
        raw = json.dumps({"refused": leg.reason}) if leg.broker_refused else None
        self._write(leg, "broker_response", reason_code="TRANSPORT_UNKNOWN", raw=raw)

    def refused(self, leg: Leg, code: str) -> None:
        if leg.state is S.SENT:
            leg.acked_at = leg.acked_at or self.now()  # a refusal is the broker's answer too
        leg.state = step(leg.state, S.REFUSED)
        leg.reason = code[:32]
        self._write(leg, "rejected", reason_code=leg.reason)

    def evidence(self, cid: str, o: BrokerOrder, source: str = "POLL") -> int:
        """Apply the broker's view of a leg. Returns the newly filled quantity (0 when nothing new). Idempotent:
        the same evidence twice changes nothing and books nothing twice."""
        leg = self.legs.get(cid)
        if leg is None:
            return 0
        before_state, before_fill = leg.state, leg.filled_qty
        written_before = len(leg.history)
        was_unresolved = leg.state in UNRESOLVED or leg.state is S.ABSENT
        new = merge(leg.state, from_broker(o))
        if leg.state is S.ABSENT and new is not S.ABSENT:
            leg.reopened = True
        leg.state = new
        if o.id:
            leg.broker_id = o.id
            self.by_broker_id[o.id] = cid
        leg.status = o.status
        leg.group_id = o.group_id or leg.group_id
        delta = max(o.filled_qty - leg.filled_qty, 0)
        # the price of a fill on record without one: it has no row of its own in the journal yet (LO-19)
        priced = bool(leg.filled_qty) and leg.avg_price is None and o.filled_avg_price is not None
        if delta:
            leg.filled_qty = o.filled_qty
        if delta or priced:
            leg.avg_price = o.filled_avg_price or leg.avg_price
        if before_state is S.SENT:
            leg.acked_at = leg.acked_at or self.now()
            self._write(leg, "broker_response", order=o)
        wire = broker_raw(o)  # the broker's own order (its filled_at) on every row this answer produces
        if (delta or priced) and leg.avg_price is not None:
            ev = "fill" if leg.state is S.FILLED or leg.filled_qty >= leg.request.qty else "partial_fill"
            self._write(leg, ev, order=o, avg_price=float(leg.avg_price), qty_filled=leg.filled_qty, raw=wire)
        if leg.state is S.CANCELED and before_state is not S.CANCELED:
            self._write(leg, "cancel_confirmed", order=o, raw=wire)
        elif leg.state in (S.REJECTED, S.EXPIRED) and before_state is not leg.state:
            self._write(leg, "rejected", order=o, reason_code="BROKER_" + leg.state.value.upper(), raw=wire)
        if was_unresolved and leg.state not in UNRESOLVED and leg.state is not S.ABSENT:
            self._write(leg, "resolved", order=o, reason_code=("LATE_" if leg.reopened else "FOUND_") + source[:20])
        if before_state == leg.state and before_fill == leg.filled_qty:
            return 0
        if len(leg.history) == written_before:  # a change no event above recorded: journal the status itself
            self._write(leg, "broker_response", order=o)
        return delta

    def cancel_requested(self, leg: Leg) -> None:
        if leg.state in (S.WORKING, S.PARTIAL, S.CANCEL_REQUESTED):
            leg.state = step(leg.state, S.CANCEL_REQUESTED)
            self._write(leg, "cancel_requested", broker_order_id=leg.broker_id)

    def pending(self, leg: Leg) -> None:
        if leg.state is S.UNKNOWN:
            leg.state = step(leg.state, S.PENDING_UNRESOLVED)
            leg.pending_since = leg.pending_since or self.now()
            self._write(leg, "pending_unresolved", reason_code="NOT_FOUND_AFTER_TIMEOUT")

    def absent(self, leg: Leg) -> None:
        leg.state = step(leg.state, S.ABSENT)
        self._write(leg, "resolved", reason_code="ABSENT_AFTER_WINDOW")

    # ---- reading ---------------------------------------------------------------------------------------------
    def for_intent(self, intent_id: str) -> list[Leg]:
        return [x for x in self.legs.values() if x.intent_id == intent_id]

    def unresolved(self) -> list[Leg]:
        return [x for x in self.legs.values() if x.unresolved]

    def next_seq(self, intent_id: str, kind: str) -> int:
        """The number after the highest one used, never a count: a leg given back by the broker (`adopt`) can be the
        second of its kind with the first known to nobody, and an id is never used twice."""
        used = [x.cid for x in self.legs.values() if x.intent_id == intent_id and x.kind == kind]
        return max((leg_seq(c) for c in used), default=-1) + 1

    # ---- restart ---------------------------------------------------------------------------------------------
    def replay(self, records: Iterable[dict[str, Any]]) -> None:
        """Rebuild every leg from the journal. Writes nothing."""
        for r in records:
            if r.get("schema") != "quantdesk/order_event@1" or not r.get("client_order_id"):
                continue
            cid, ev = str(r["client_order_id"]), r["event"]
            if ev in PROTECTION_EVENTS:
                continue  # evidence for the report, not a step of the leg's life
            if ev == "sent":
                kind, req, by = request_from_json(str(r["raw"]))
                self.legs[cid] = Leg(
                    cid, r["intent_id"], r["engine"], kind, req, parse_ts(r["ts"]), state=S.SENT, requested_by=by
                )
                continue
            leg = self.legs.get(cid)
            if leg is None:
                continue
            leg.history.append(ev)
            if ev == "broker_response" and r.get("reason_code") == "TRANSPORT_UNKNOWN":
                leg.broker_refused = _refusal(r.get("raw"))
            if (
                leg.state is S.SENT
                and leg.acked_at is None
                and ev in ("broker_response", "rejected")
                and r.get("reason_code") != "TRANSPORT_UNKNOWN"
            ):
                leg.acked_at = parse_ts(r["ts"])
            if r.get("broker_order_id"):
                leg.broker_id = r["broker_order_id"]
                self.by_broker_id[leg.broker_id] = cid
            if r.get("qty_filled") is not None:
                leg.filled_qty = max(leg.filled_qty, int(r["qty_filled"]))
            if r.get("avg_price") is not None:
                leg.avg_price = Decimal(str(r["avg_price"]))
            status = r.get("broker_status")
            if status:
                leg.status = status
            leg.state = _replayed(leg.state, ev, r.get("reason_code"), status, leg)
            if leg.state is S.PENDING_UNRESOLVED and leg.pending_since is None:
                leg.pending_since = parse_ts(r["ts"])
        for leg in self.legs.values():
            if leg.state is S.SENT and leg.acked_at is None:
                leg.ack_unmeasured = True  # sent before the restart, answered (if ever) after it
        self.on_replayed()


def _refusal(raw: object) -> bool:
    """Whether the row of a send with no order in its answer says that the broker refused it (`Outbox.unknown`). The
    list is asked again here: a row written when it was longer, with another answer, says no refusal."""
    try:
        doc = json.loads(str(raw))
    except ValueError:
        return False
    return isinstance(doc, dict) and str(doc.get("refused")) in REFUSED_BY_BROKER


def _replayed(cur: S, ev: str, reason: str | None, status: str | None, leg: Leg) -> S:
    if ev == "broker_response" and reason == "TRANSPORT_UNKNOWN":
        return S.UNKNOWN
    if ev == "pending_unresolved":
        return S.PENDING_UNRESOLVED
    if ev == "resolved" and reason == "ABSENT_AFTER_WINDOW":
        return S.ABSENT
    if ev == "rejected" and status is None and leg.broker_id is None:
        return S.REFUSED
    if ev == "cancel_requested":
        return S.CANCEL_REQUESTED if cur not in TERMINAL else cur
    if status:
        snap = BrokerOrder(
            id=leg.broker_id or "",
            client_order_id=leg.cid,
            symbol=leg.request.symbol,
            side=leg.request.side,
            qty=leg.request.qty,
            filled_qty=leg.filled_qty,
            type=leg.request.type,
            limit_price=None,
            stop_price=None,
            tif=leg.request.tif,
            status=status,
        )
        target = from_broker(snap)
        if cur is S.ABSENT and target is not S.ABSENT:
            leg.reopened = True
        try:
            return merge(cur, target)
        except Exception:  # noqa: BLE001 — a journal written by this code always replays; keep the later state
            return target
    return cur
