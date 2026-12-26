"""Where does a close stop selling when the minute's broker calls are used up by ordinary polls, as in a real night?
args: <shard> <shards> <out> [filter]. Every run: one option contract under its stop, 600 s after the close is asked."""
import json, os, random, shutil, sys, tempfile, datetime as dt
from pathlib import Path
root = Path(os.environ.get("EDGE_ROOT", ".")).resolve(); sys.path[:0] = [str(root / "src"), str(root / "tests"), str(root / "scripts")]
from quantdesk_core.clock import ET
from quantdesk_execution import runtime
from quantdesk_execution.broker.base import TransportError
from quantdesk_execution.broker.budget import BudgetExhausted
from unit.test_lot_shown_free_late import OCC, Scene
class J(Scene):
    rnd = None  # +-30 % on every answer and every cancel, never one fixed beat
    @property
    def call_s(self): return self._c * self.rnd.uniform(0.7, 1.3) if self.rnd else self._c
    @call_s.setter
    def call_s(self, v): self._c = v
    @property
    def land(self): return self._l * self.rnd.uniform(0.7, 1.3) if self.rnd and self._l else self._l
    @land.setter
    def land(self, v): self._l = v
    @property
    def late(self):  # how late the lot shows free: drawn anew for every stop that has gone
        if not self.rnd or not self._v: return self._v
        n = sum(x.status == "canceled" for x in self.r.b.orders.values())
        while len(self._draws) <= n: self._draws.append(self._v * self.vary.uniform(0.7, 1.3))
        return self._draws[n]
    @late.setter
    def late(self, v): self._v, self._draws, self.vary = v, [], random.Random(7)
def go(who, call, land, late, warm, seed, hang=0.0, extra=0, variant="base"):
    d = tempfile.mkdtemp(); first = who.split("+")[0]; top = who.split("+")[-1]
    s = J(Path(d), late=late, land=land, who=first, call_s=call); pick = random.Random(seed); s.rnd = pick if seed >= 0 else None; s.vary = random.Random(1000 + seed); r, b = s.r, s.r.b; hits = [0]
    if hang:
        def down(): hits[0] += 1; r.clock.sleep(hang); raise ConnectionError("hangs")
        r.gw.arm_source = down
    if top == "session": r.clock.t = r.clock.t.astimezone(ET).replace(hour=15, minute=48, second=0)
    nxt = [r.clock().timestamp()]
    def other():  # the other routine calls of a real night (`extra` a minute), before and after the close is asked
        while extra and nxt[0] <= r.clock().timestamp():
            nxt[0] += 60 / extra
            try: s.budget.take("routine")
            except BudgetExhausted: pass
    if warm: r.clock.on_sleep.append(other)
    if warm:
        end = r.clock.t.astimezone(ET).replace(hour=15, minute=49, second=59) - dt.timedelta(seconds=pick.uniform(0, 3)) if top == "session" else r.clock() + dt.timedelta(seconds=90 + pick.uniform(0, 4))
        while r.clock() < end: s.poll()
    else:
        for _ in range(3): s.poll()
        if top == "session": r.clock.t = r.clock.t.astimezone(ET).replace(hour=15, minute=49, second=59)
        else: r.clock.sleep(pick.uniform(0, 4))
    t_ = s.budget._t(); room = {k: s.budget._w[k].free(t_) for k in ("routine", "protect")}
    assert b.held_qty(OCC) == 1 and len(b.resting_stops(OCC)) == 1
    if variant != "base":  # while the close is asked for and the lot is held: reads that a close does not need are left out
        whole, lists, n = b.account, b.open_orders, [0]
        def account():
            n[0] += 1
            if b.held_qty(OCC) and n[0] % 5: raise TransportError("NOT_ASKED")
            return whole()
        def open_orders():
            if variant == "half" and b.held_qty(OCC) and n[0] % 2: raise TransportError("NOT_ASKED")
            return lists()
        b.account, b.open_orders = account, open_orders
    s.start = r.clock(); n0 = len(s.calls); m = [0.0, 0.0, 0.0, s.at]; canc = [0]
    def step():
        now = s.at; g = now - m[3]; m[3] = now
        naked = b.held_qty(OCC) > 0 and not [x for x in b.working(OCC) if x.side == "sell"]
        m[0] = m[0] + g if naked else 0.0; m[1] = max(m[1], m[0]); m[2] += g if naked else 0
    r.clock.on_sleep.insert(0, step)
    ask = 0.0 if first == "exit" else None; killed = False; pages = {}
    if who == "kill": r.kill(3, "options_clone"); killed = True
    while s.at < 600 and b.held_qty(OCC) > 0:
        if ask is not None and s.at >= ask: s.ask(); ask = s.at + 10  # the bot asks again every 10 s
        if who == "exit+kill" and not killed and s.at >= 3: r.kill(3, "options_clone"); killed = True
        s.poll()
        for p in r.pages:
            c = p.split("_T")[0]
            if runtime.page_priority(c) == 5: pages.setdefault(c, round(s.at))
    h = b.held_qty(OCC); shutil.rmtree(d, ignore_errors=True)
    if hang: assert hits[0] >= 3
    mine = [c for c in s.calls[n0:] if c[1] == "cancel" and c[3]]
    return dict(room=[room["routine"], room["protect"]], sold=round(s.at, 1) if h == 0 else None, held=h, bare=round(m[1], 1), tot=round(m[2], 1), cancels=len(mine), local_refused=sum(not c[3] for c in s.calls[n0:]), rings=pages)
def jobs():
    for variant in ("base", "account", "half"):
        for who in ("kill", "exit+kill", "session"):
            for call in (0.1, 0.2, 0.3):
                for land in (1.0, 5.0, 8.0):
                    for late in (0.0, 3.0, 5.0, 7.0):
                        for seed in range(31, 51): yield ("cure", who, call, land, late, True, seed, 0.0, 10, variant)
if __name__ == "__main__":
    k, n, out = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]; todo = [j for j in jobs()]
    if len(sys.argv) > 4: todo = [j for j in todo if sys.argv[4] in json.dumps(j)]
    print("jobs", len(todo), "here", len(todo[k::n]), flush=True)
    with open(out, "w") as f:
        for name, *a in todo[k::n]:
            try: x = go(*a)
            except Exception as e: x = {"error": repr(e)[:300]}
            line = json.dumps(dict(zip(("name", "who", "call", "land", "late", "warm", "seed", "hang", "extra", "variant"), (name, *a))) | x); f.write(line + "\n"); f.flush(); print("ROW " + line, flush=True)
