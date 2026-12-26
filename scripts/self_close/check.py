"""check.py <dir of setup.sh> <out dir>: do the order ids of the nights read as ours, with the scorer's own functions?
Exit 1 when one does not, when a night broke, or when a case has no night that did what it is for."""
import collections, json, sys
from pathlib import Path
D, OUT = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(); sys.dont_write_bytecode = True
sys.path[:0] = [str(D/"score"/"src")]
import quantdesk_research
assert Path(quantdesk_research.__file__).is_relative_to(D/"score")
from quantdesk_research.rehearsal import armed
def wrong(r):
    rows, entry, out = r["rows"], r["entry"], []
    if r["crash"]: out.append("the night broke: " + r["crash"])
    if not entry or r["bought"] != 1: return out + ["nothing bought"]
    if r["foreign"] or r["other_trade"] or r["not_journaled"]: out.append(f"at the broker, not ours or on no record: {r['foreign']} {r['other_trade']} {r['not_journaled']}")
    n = sum(armed.order_not_ours(x) for x in rows)
    if n: out.append(f"{n} rows the scorer does not read as ours")
    if any(x["client_order_id"] and armed._leg_of(x) not in ("e", "p", "x", "f") for x in rows): out.append("a leg with no letter of ours")
    if r["held"] or r["sold"] != 1: out.append(f"held {r['held']}, sold {r['sold']} at the end")
    if r["violations"]: out.append("asked of the broker: " + str(r["violations"]))
    filled = {x["client_order_id"][-2:] for x in rows if x["event"] == "fill" and armed._leg_of(x) in ("p", "x", "f")}
    if sorted(filled) != r["closed_by"]: out.append(f"closed by {r['closed_by']} at the broker, by {sorted(filled)} on record")
    stop = armed.closed_by_the_stop(rows, entry) is not None
    if stop != (r["closed_by"] in (["p0"], ["p1"], ["p2"], ["p3"])): out.append(f"the scorer says closed by the stop: {stop}; the broker: {r['closed_by']}")
    if any(not x["broker_filled_at"] for x in rows if x["event"] == "fill"): out.append("a fill with no time of the broker's")
    if r["state"] == "closed" and r["reason"] == "broker-stop" and r["closed_by"][0][0] != "p": out.append("the bot says broker-stop, another order sold")
    if not armed.over_one_contract(rows)[1]: out.append("the entry's quantity cannot be read")
    return out
def meant(r):
    """Did the night do what its case is for?"""
    said = " ".join(r["said"]); own = {"expiry": "f", "session": "f", "silent": "f", "database": "f", "orders": "x"}[r["why"].split("-")[0]]
    if r["why"].startswith("database-") and not (r["option"] or "")[3:9] > "261228": return False  # the contract had to run out later
    if r["why"] == "session" and not (r["option"] or "")[3:9] > "261228": return False
    if r["why"] == "database-later" and r["bad"] == "nofill" and r["back"]: own = "xf"  # the bot sells it later
    if r["bad"] != "stop" and (not r["closed_by"] or r["closed_by"][0][0] not in own): return False  # somebody else closed it
    return {"none": True, "answer": any(x["reason_code"] == "TRANSPORT_UNKNOWN" for x in r["rows"]), "dies": "no record" in said and r["found"] > 0,
            "nofill": sum(x["event"] == "sent" and armed._leg_of(x) in ("x", "f") for x in r["rows"]) > 1, "stop": "the stop fills" in said, "stopdies": "no record" in said and r["found"] > 0}[r["bad"]]
R = [json.loads(l) for p in sorted(OUT.rglob("nights-*.jsonl")) for l in p.read_text().splitlines()]; bad = 0
# the check itself: a night that is right, with one id that is not ours, must be told
good = next((r for r in R if not wrong(r)), None)
if good:
    for cid in ("9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d", good["entry"][:-1] + ("0" if good["entry"][-1] != "0" else "1") + "-f0", None):
        x = json.loads(json.dumps(good)); [y.update(client_order_id=cid) for y in x["rows"] if y["event"] == "fill" and armed._leg_of(y) != "e"]
        assert any("does not read as ours" in m or "not ours" in m or "rows the scorer" in m for m in wrong(x)), cid
by = collections.defaultdict(list)
for r in R: by[(r["why"], r["bad"], "bot back" if r["back"] else "bot gone")].append(r)
print(f"{len(R)} nights, {len(by)} cases"); print(f"{'case':34}{'nights':>7}{'as meant':>9}{'wrong':>6}{'R2 bad':>7}{'R3 bad':>7}  closed by | bot's state and reason")
for k, rs in sorted(by.items()):
    w = [m for r in rs for m in wrong(r)]; ok = sum(bool(meant(r)) for r in rs); bad += len(w) + (ok < len(rs))
    r2 = sum(armed._r2(r["rows"]) != "PASS" for r in rs); r3 = collections.Counter(armed._r3(r["rows"], {"eod": {"orphans": 0}}) for r in rs)
    c = lambda f: ", ".join(f"{a} {n}" for a, n in collections.Counter(map(f, rs)).most_common(5))
    print(f"{' '.join(k):34}{len(rs):7}{ok:9}{sum(bool(wrong(r)) for r in rs):6}{r2:7}{len(rs) - r3['PASS']:7}  {c(lambda r: '+'.join(r['closed_by']) or 'nothing')} | {c(lambda r: str(r['state']) + '/' + str(r['reason']))}")
    for m, n in collections.Counter(w).most_common(4): print("      WRONG", n, m[:230])
    for m, n in collections.Counter(str(x)[25:180] for r in rs for x in r["poll_failures"][:1] + r["loop_errors"][:1]).most_common(2): print("      logged", n, m)
print("\nBOOKS, COVER AND PAGES"); worst = lambda r, k: max([x[1] for x in r[k]] or [0]); name = lambda r: f"{r['why']} {r['bad']} {'back' if r['back'] else 'gone'} #{r['seed']}"
shut = lambda r: bool(r["books"]) and all(st == "closed" and h == 0 for st, h in r["books"]) and bool(r["bot_book"]) and all(st == "closed" for st, _ in r["bot_book"])
print("closed in both books:", sum(map(shut, R)), "of", len(R)); print("sold a night:", dict(collections.Counter(r["sold"] for r in R)), "| held at the end:", dict(collections.Counter(r["held"] for r in R)))
for r in R:
    if not shut(r): print("  NOT CLOSED IN BOTH", name(r), "order service", r["books"], "bot", r["bot_book"])
for k in ("bare", "sell_alone"):
    v = sorted((worst(r, k) for r in R), reverse=True); print(f"{k}: longest {v[0]} s, median {v[len(v)//2]} s, nights over 20/60/120 s: {sum(x > 20 for x in v)}/{sum(x > 60 for x in v)}/{sum(x > 120 for x in v)}")
    for r in sorted(R, key=lambda r: -worst(r, k))[:10]: print("   ", worst(r, k), name(r), r[k][:6], "|", "; ".join(r["said"])[:260])
print("the rig's own longest bare:", max(r["rig_bare"] for r in R)); print("rang, nights:", dict(collections.Counter(p for r in R for p in {c for _, c in r["rang"]}).most_common()))
for k, rs in sorted(by.items()): print(f"  {' '.join(k):34} bare {max(worst(r, 'bare') for r in rs):6} sell alone {max(worst(r, 'sell_alone') for r in rs):6} rang {dict(collections.Counter(p for r in rs for p in {c for _, c in r['rang']}))}")
print("ALL READ AS OURS" if not bad and R else f"{bad} WRONG"); sys.exit(1 if bad or not R else 0)
