"""What happened round the longest times in which a trade of a night had neither a stop nor a sell.

probe_db5_trace.py <mode> <seed,seed,...> [<gaps of at least s>]: ONE, CLEAN, RATE and VIEW as in probe_db4_nights.py."""

import datetime as dt
import sys

import probe_db4_nights as nights

mode, seeds, least = sys.argv[1], sys.argv[2].split(","), float(sys.argv[3]) if len(sys.argv) > 3 else 10.0
for seed in seeds:
    _, log, renewal = nights.night(int(seed), mode)
    began = nights.night.info["began"]
    print(f"NIGHT {seed} {mode}, times from the start of the night;", nights.night.info, nights.night.met, flush=True)
    timed = [x for x in log if isinstance(x[0], float)]
    notes = [
        ((dt.datetime.fromisoformat(n[0]) - nights.night.t0).total_seconds(), "NOTE", *n[1:])
        for x in log
        if x[0] == "notes"
        for n in x[3]
    ]
    print("  pages", next(x[1] for x in log if x[0] == "pages"))
    timed = sorted(timed + notes, key=lambda x: x[0])
    marks = [i for i, x in enumerate(timed) if x[1] == "BARE"]
    found = 0
    for i in marks:
        what = timed[i][3]
        end = next((j for j in range(i, len(timed)) if timed[j][1] == "COVERED" and timed[j][0] > timed[i][0]), len(timed) - 1)
        if timed[end][0] - timed[i][0] < least:
            continue
        found += 1
        print(f"  GAP of {what} from {timed[i][0] - began:.1f} to {timed[end][0] - began:.1f}")
        first = next(j for j in range(len(timed)) if timed[j][0] >= timed[i][0] - 14)
        rows, last, same = [], None, 0
        for x in timed[first : end + 6]:
            key = tuple(str(z)[:90] for z in x[1:])
            rows.append((round(x[0] - began, 2), " ".join(key)))
        if len(rows) > 170:
            rows = rows[:110] + [("...", f"{len(rows) - 160} lines left out")] + rows[-50:]
        for a, b in rows:
            print("   ", a, b)
    if not found and mode == "slow":  # a night looked at for another reason: all of it
        for x in timed:
            print("   ", round(x[0] - began, 2), " ".join(str(z)[:200] for z in x[1:]))
    sys.stdout.flush()
