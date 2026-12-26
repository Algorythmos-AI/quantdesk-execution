"""Made-up nights in which the order service itself closes the trade, beside the real bot. Every price, id and time is made up.

nights.py <dir of setup.sh> <out dir> <part> <parts> <nights a case>

Why it closes:  expiry    the contract runs out today: 75 min before the close
                session   any other contract: 10 min before the close
                silent    the bot stopped, no heartbeat for 10 min
                database  the lease store cannot be reached for 45 s
                database-later  the same, with a contract that runs out tomorrow: no expiry rule sells it at 14:45
                database-mute   the same, and the bot's own sells never arrive: only the session's end is left
                orders    not a close of its own: the bot's own sell, for the faults below
For the first two the bot's own sells never arrive (its reads and heartbeats do), else it would close before them.
What goes wrong with the closing sell:
                none
                answer    the broker has it, the answer never came
                dies      the disk takes neither the journal nor the trade's file, the process ends once it is out, the next one repairs
                nofill    nobody buys for a while: more than one try
                stop      the stop at the broker fills at that moment
                stopdies  the process ends once the STOP is out, unrecorded; the close comes later
Then the bot comes back, or not.
"""
import contextlib, dataclasses, re, errno, hashlib, io, itertools, json, os, random, shutil, sys, tempfile, time, datetime as dt
from pathlib import Path
D, OUT, PART, PARTS, N = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), *map(int, sys.argv[3:6])
sys.dont_write_bytecode = True
sys.path[:0] = [str(D/"bot"/"src"), str(D/"bot"), str(D/"oms"/"src")]
import quantdesk_execution, quantdesk_options_clone
assert Path(quantdesk_execution.__file__).is_relative_to(D/"oms") and Path(quantdesk_options_clone.__file__).is_relative_to(D/"bot")
from quantdesk_core import ledger, ids
from tests.night import faulted, joined
import httpx
os.fsync = lambda fd: None
import fcntl
_f = fcntl.fcntl; fcntl.fcntl = lambda fd, cmd, *a: 0 if cmd == getattr(fcntl, "F_FULLFSYNC", 51) else _f(fd, cmd, *a)
class Died(BaseException): pass
secs = lambda s: dt.timedelta(seconds=s)
WHY = ("expiry", "session", "silent", "database", "orders"); BAD = ("none", "answer", "dies", "nofill", "stop", "stopdies"); BACK = (True, False)
MORE = [("database-later", b, k) for b in ("none", "nofill", "stop") for k in BACK] + [("database-mute", b, True) for b in ("nofill", "answer")]
CASES = [c for c in itertools.product(WHY, BAD, BACK) if not (c[0] in ("expiry", "session", "orders") and not c[2])] + MORE
ENDS = {"expiry": "15:20", "session": "16:05"}

class Case(joined.Night):
    def __init__(s, tmp, why, bad, back, rnd):
        super().__init__(tmp, start="10:20"); s.cover = [(s.clock(), "flat")]; s.rang = []; s.why, s.bad, s.back, s.rnd = why.split("-")[0], bad, back, rnd; s.mute = s.why in ("expiry", "session") or why.endswith("-mute")
        s.open_at = s.went = s.returns = s.hit = s.restart_at = s.boot_at = None; s.said = []; s.full = False; s.fills_from = None; s.deaths = 0
        s.wait0 = rnd.uniform(60, 1500)                                         # from the stop at rest to the fault
        s.gone_s = {"silent": rnd.uniform(700, 1500), "database": rnd.choice((rnd.uniform(46, 70), rnd.uniform(70, 125), rnd.uniform(125, 400)))}.get(s.why, 0)
        if s.why == "session" or "-" in why: faulted.FaultedNight.contract_expires(s, s.clock().date() + dt.timedelta(days=1))
        s.hooks(); inner = s.wire.handle_request
        def wire(req):
            if s.boot_at: raise httpx.ConnectError("nobody listens", request=req)
            if s.mute and req.method == "POST" and req.url.path == "/v1/intents" and json.loads(req.content or b"{}").get("kind") in ("exit", "flatten"):
                raise httpx.ConnectError("never arrived", request=req)
            return inner(req)
        s.wire.handle_request = wire
        real = ledger.append
        def append(*a, **k):
            if s.full and Path(a[0]) == s.rig.data/"journal"/"execution.jsonl": raise ledger.LedgerWriteError("no space")
            return real(*a, **k)
        s.real_append, s.append = real, append
    def note(s, *w): s.said.append(f"{s.clock().time().isoformat('seconds')} " + " ".join(map(str, w)))
    def hooks(s):
        """On the process that runs now: what it sends, and how it can die."""
        gw, b = s.rig.gw, s.b
        gw.hb = gw.kill.hb = type(gw.hb)(gw.lim.heartbeat_max_s, monotonic=s._epoch); gw.standing._started = s._epoch()  # the rig leaves these on the real clock
        save = s.rig.oms.store.save
        def saves(*a, **k):
            if s.full: raise OSError(errno.ENOSPC, "no space")
            return save(*a, **k)
        s.rig.oms.store.save = saves
        send = s.rig.sender.send
        def sends(kind, *a, **k):
            """No record is made of this one order; the process ends as soon as the broker has it."""
            dies = not s.deaths and ((kind == "protect" and s.bad == "stopdies" and s.open_at is None) or (kind in ("exit", "flatten") and s.bad == "dies"))
            if dies: s.full = True
            leg = send(kind, *a, **k)
            if dies: s.deaths += 1; s.note("sent", kind, "with no record, the process ends"); raise Died
            return leg
        s.rig.sender.send = sends
        if getattr(s, "place", None): return
        s.place = b.place
        def place(req):
            stop = req.type in ("stop", "stop_limit"); sell = req.side == "sell" and not stop
            if sell and s.hit is None:
                s.hit = s.clock(); s.note("first closing sell", req.client_order_id[-3:])
                if s.bad == "answer": b.fail_next_place = "lost_response"
                if s.bad == "nofill": s.fills_from = s.clock() + secs(s.rnd.uniform(20, 90))
            return s.place(req)
        b.place = place
        cancel = b.cancel
        def cancels(i, **k):
            r = b.orders.get(i)
            if s.bad == "stop" and s.hit is None and r is not None and r.type in ("stop", "stop_limit") and s.armed_to_sell() and s.x.statuses.can_fill(r.status):
                s.hit = s.clock(); s.note("the stop fills as its cancel is asked"); b.fill(r.id, str(s.script.quote(r.symbol)[0])); return None
            return cancel(i, **k)
        b.cancel = cancels
    def armed_to_sell(s): return s.open_at is not None
    def look(s):
        """What covers the lot at the broker, at every look (once a second at least): a stop, a sell alone, or nothing; and when a page went out."""
        super().look(); now = s.clock(); held = {o: int(v[0]) for o, v in s.b.pos.items() if int(v[0]) > 0}; how = "flat"
        for o, q in held.items():
            up = [r for r in s.b.working(o) if r.side == "sell" and r.status != "held"]; left = lambda rs: sum(r.qty - r.filled for r in rs)
            stop = left([r for r in up if r.type in ("stop", "stop_limit")]); how = "stop" if stop >= q else "sell alone" if left(up) >= q else "nothing"
        if s.cover[-1][1] != how: s.cover.append((now, how))
        for code in s.rig.pages[len(s.rang):]: s.rang.append((now.time().isoformat("seconds"), code))
    def spans(s, how): return [(a[0].time().isoformat("seconds"), round((b[0] - a[0]).total_seconds(), 1)) for a, b in zip(s.cover, s.cover[1:] + [(s.clock(), "end")]) if a[1] == how]
    def match(s):
        if s.fills_from and s.clock() < s.fills_from:
            quote, s.script.quote = s.script.quote, lambda occ: None if any(r.symbol == occ and r.side == "sell" for r in s.b.orders.values()) else type(s.script).quote(s.script, occ)
            try: return super().match()
            finally: s.script.quote = quote
        return super().match()
    def gateway_poll(s):
        if s.boot_at: return None
        try: return super().gateway_poll()
        except Died: s.dead(); return None
    def dead(s): s.boot_at = s.clock() + secs(s.rnd.uniform(5, 200)); s.note("down")
    def bot_step(s):
        try: return super().bot_step()
        except Died:
            s.dead(); s.errors = 0; s.next_step = s.clock() + secs(1)
    def instant(s, poll):
        now = s.clock()
        if s.boot_at and now >= s.boot_at:
            s.boot_at = None; s.full = False; s.rig.restart(); s.rig.gw.lock = s.rig.gw.lock; s.hooks()
            s.handler = s.x.http_api.handler(s.rig.gw, s.x.keys, joined.VERSION, clock=s._epoch); s.wire.handler_cls = s.handler; s.note("up again")
        if s.open_at is None and s.r and any(p.state == "open" for p in s.r.plans) and not s.boot_at and any(x.get("event") == "protected" for x in s.rig.journal.records()):
            s.open_at = now; s.note("bought, its stop rests")
            p = next(p for p in s.r.plans if p.state == "open"); up = round(p.fill + 0.10, 2)
            if s.why not in ("expiry", "session"): s.script.bid_paths[p.symbol] = lambda t: up  # just in profit: the bot's 5 minutes do not end it
            s.went = now + secs(s.wait0)
        if s.went and now >= s.went:
            s.went = None
            if s.why == "silent": s.next_step = s.next_beat = None; s.quiet = True; s.returns = now + secs(s.gone_s); s.note("the bot stops")
            if s.why == "database": s.rig.lease_store.down = True; s.returns = now + secs(s.gone_s); s.note("the store is lost")
            if s.why == "orders": s.r.off["test"] = "test"; p = next(p for p in s.r.plans if p.state == "open"); s.script.bid_paths[p.symbol] = lambda t: 9.0; s.note("the price rises, the bot sells")
        if s.returns and now >= s.returns:
            s.returns = None
            if s.why == "database": s.rig.lease_store.down = False; s.note("the store is back")
            if s.why == "silent" and s.back: s.next_step = s.next_beat = s.clock(); s.note("the bot goes on")
        if s.why == "database" and not s.back and s.hit and not getattr(s, "off", 0): s.off = 1; s.next_step = s.next_beat = None; s.note("the bot stops for good")
        return super().instant(poll)

def rows(n): return [x for x in n.rig.journal.records() if x.get("schema") in ("quantdesk/order_event@1", "quantdesk/intent@1")]
def staged(xs):
    """The fields the evening's staging keeps of an order row (infra bin/qd-rehearsal)."""
    out = []
    for x in xs:
        if x["schema"] != "quantdesk/order_event@1": continue
        raw = x.get("raw"); raw = json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else {}
        cid, sent = str(x.get("client_order_id") or ""), x["event"] == "sent"; q = raw.get("qty")
        row = {**{k: x.get(k) for k in ("event", "seq", "intent_id", "engine", "client_order_id", "qty_filled", "reason_code", "reason_codes", "ts", "broker_status")},
               "order_type": raw.get("type") if sent else None, "qty": q if sent and re.search("-e[0-9]+$", cid) and isinstance(q, int) else None,
               "broker_filled_at": raw.get("filled_at") if x["event"] in ("fill", "partial_fill") else None}
        out.append({k: None if v == "" else v for k, v in row.items()})
    return out
def one(why, bad, back, seed):
    rnd = random.Random(f"{why}/{bad}/{back}/{seed}"); T = Path(tempfile.mkdtemp()); n = Case(T, why, bad, back, rnd); ledger.append = n.append
    crash = None
    try:
        with contextlib.redirect_stdout(io.StringIO()): n.run(until="16:05" if "-" in why or (why, bad) == ("database", "nofill") else ENDS.get(why, "11:45"))
    except Exception as e: crash = f"{type(e).__name__}: {e}"[:300]
    finally: ledger.append = n.real_append
    xs = rows(n); ours = set()
    for x in xs:
        if x["schema"].endswith("order_event@1") and x.get("client_order_id"): ours.add(x["client_order_id"])
    at_broker = [r for r in n.b.orders.values()]
    plan = n.r.plans[0] if n.r and n.r.plans else None
    r = dict(why=why, bad=bad, back=back, seed=seed, crash=crash, said=n.said, state=plan and plan.state, reason=plan and plan.exit_reason,
        entry=plan and plan.entry_id, closed_by=sorted({r.cid[-2:] if ids.is_ours(r.cid) else r.cid for r in at_broker if r.side == "sell" and r.filled}),
        sold=sum(int(r.filled) for r in at_broker if r.side == "sell"), bought=sum(int(r.filled) for r in at_broker if r.side == "buy"),
        held=sum(int(v[0]) for v in n.b.pos.values()), working=[r.cid[-2:] for r in at_broker if n.x.statuses.can_fill(r.status)],
        foreign=[r.cid for r in at_broker if not ids.is_ours(r.cid, "options_clone")], option=next((r.symbol for r in at_broker), None), closes=[(str(t.closed_at if hasattr(t, "closed_at") else ""), str(t.exit_reason)) for t in n.rig.oms.trades.values()], not_journaled=[r.cid[-3:] for r in at_broker if r.cid not in ours],
        other_trade=[r.cid for r in at_broker if plan and not r.cid.startswith(plan.entry_id + "-")],
        found=sum("ORDER_FOUND_AT_BROKER" in str(t.history if hasattr(t, "history") else vars(t)) for t in n.rig.oms.trades.values()),
        books=[(t.state, t.held) for t in n.rig.oms.trades.values()], bot_book=[(p.state, p.exit_reason) for p in (n.r.plans if n.r else [])],
        bare=n.spans("nothing"), sell_alone=n.spans("sell alone"), rang=n.rang, rig_bare=n.seen.unprotected_s, pages=sorted({p for p in n.rig.pages}), violations=n.seen.violations[:3], poll_failures=n.seen.poll_failures[:3], loop_errors=n.seen.loop_errors[:3])
    return n, T, xs, r
if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True); jobs = [(c, i) for c in CASES for i in range(N)][PART::PARTS]; t0 = time.time(); seen = {}
    with open(OUT/f"nights-{PART}.jsonl", "a") as out:
        for (c, i) in jobs:
            n, T, xs, r = one(*c, i); r["rows"] = staged(xs)
            shape = "|".join([*map(str, c), str(r["state"]), str(r["reason"]), *("{event}{leg}{code}".format(event=x["event"], leg=(x["client_order_id"] or "")[-3:], code=x.get("reason_code") or "") for x in r["rows"])])
            r["kind"] = hashlib.sha1(shape.encode()).hexdigest()[:10]; out.write(json.dumps(r) + "\n"); out.flush()
            k = OUT/"kinds"/("-".join(map(str, c)) + "-" + r["kind"])
            if not k.exists() and seen.get(c, 0) < 3:   # up to three whole nights a case, for the scorer's own run
                seen[c] = seen.get(c, 0) + 1; k.mkdir(parents=True); shutil.copy(n.rig.data/"journal"/"execution.jsonl", k/"execution.jsonl")
                shutil.copytree(T/"bot"/"state", k/"state"); (k/"trace.txt").write_text("\n".join(n.said) + "\n"); (k/"night.json").write_text(json.dumps({x: y for x, y in r.items() if x != "rows"}, indent=1))
            shutil.rmtree(T, ignore_errors=True)
    print(len(jobs), "nights", round((time.time() - t0)/max(1, len(jobs)), 2), "s each")
