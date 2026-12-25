"""One read of the account view fails from shortly before the store's return: one contract, ordinary traffic.
  SECONDS_OF_FAULT...        nothing else happens
  acts SECONDS_OF_FAULT...   a kill or an exit of the same trade begins 0 to 8 s after the return
  longer LOTS:SEED,SEED ...  random nights of probe_db3_run.py full, each run 400 s longer: does a bare lot get its stop back?"""
import sys
A = sys.argv[1:]; sys.argv = ["x", "full", "0", "0", "1"]
import probe_db3_run as P
P.T0 = __import__("time").time()
o = P.Out()
READS = ("account", "positions", "open_orders")


def tell(name, m):
    print(f"{name}: bare over 20 s in {sum(x[0] > 20 for x in m)} of {len(m)}; longest (seconds, read, back at, fault starts before, cancel lands after)", sorted(m, reverse=True)[:4], flush=True)


if A[0] == "longer":
    for part in A[1:]:
        lots, seeds = part.split(":")
        for s in seeds.split(","):
            if not o.time_left(): break
            sc = P.full(int(s), lots); was = sc["end"]; sc["end"] += 400
            n = o.night(s, sc, f" first_end {was:g}")
            if n is None: continue
            late = [(k[:3], round(g[0], 1), round(g[1], 1)) for k, v in n.neither.items() for g in v if g[1] > was and g[0] < was]
            still = [x for x in late if x[2] >= n.t - 3]
            print(s, lots, "bare at the first end, until:", late, "STILL BARE 400 s LATER" if still else "ended", "restart" if any("restart as" in str(x[1]) for x in n.log) else "no restart", "fill to", [round(x[0] + sc["step"][3]) for x in n.log if x[1] == "STEP"], flush=True)
else:
    acts = A[0] == "acts"
    for D in [float(x) for x in A[acts:]]:
        for act in (("kill", "exit", "flatten") if acts else ("",)):
            m = []
            for flt in READS:
                for back in ((48, 50, 52, 56, 64, 72) if acts else (48, 50, 52, 54, 56, 60, 64, 68, 72)):
                    for x in ((0, 1, 3, 8) if acts else (0, 3)):
                        for land in ((1, 3) if acts else (.3, 1, 3)):
                            if not o.time_left(): break
                            sc = P.fault(flt, back if acts else back - x, D, land, .2, back, back + D + 100)
                            if act: sc["acts"] = [[back + x, "kill", 3] if act == "kill" else [back + x, act, 0, 1, 30]]
                            n = o.night(f"{act or 'none'}-{flt}-{D:g}-{back}-{x}-{land:g}", sc)
                            if n: m.append((round(n.nmax(), 1), flt, back, x, land))
            tell(f"fault of {D:g} s around the return{', then ' + act if act else ''}", m)
o.close()
