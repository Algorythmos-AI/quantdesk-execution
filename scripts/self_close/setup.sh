#!/usr/bin/env bash
# setup.sh <dir> <execution commit> <options-clone commit> <commit that holds tests/night> <research commit>
# Three checkouts side by side, the night's day moved to Monday 28 December 2026 in the tests' own doubles only.
set -euo pipefail
D=$1; mkdir -p "$D"; cd "$D"; U=https://github.com/Algorythmos-AI
get() { [[ -d $1 ]] || git clone -q "$U/$2" "$1"; git -C "$1" fetch -q origin; git -C "$1" checkout -q --force --detach "$3"; git -C "$1" clean -fdq; }
get oms quantdesk-execution "$2"; get bot quantdesk-options-clone "$3"; get score quantdesk-research "$5"
git -C bot checkout -q "$4" -- tests/night; git -C bot reset -q
python3 - <<'P'
from pathlib import Path
def put(p, old, new):
    s = Path(p).read_text()
    if s.count(old) != 1: raise SystemExit(f"{p}: the line to change is not there once: {old}")
    Path(p).write_text(s.replace(old, new))
put("bot/tests/doubles.py", "DAY = dt.date(2026, 12, 2)", "DAY = dt.date(2026, 12, 28)")
put("bot/tests/night/joined.py", "x == max(y for y in days if lv.week_key(y) == weeks[-1])", "x == min(y for y in days if lv.week_key(y) == weeks[-1])")  # on a Monday the last session of last week is the day before
put("oms/tests/doubles/rig.py", "while d <= dt.date(2026, 12, 31):", "while d <= dt.date(2027, 1, 29):")
put("oms/tests/doubles/rig.py", "dt.date(2026, 11, 26), dt.date(2026, 12, 25))", "dt.date(2026, 11, 26), dt.date(2026, 12, 25), dt.date(2027, 1, 1), dt.date(2027, 1, 18))")
put("oms/tests/doubles/rig.py", "dt.date(2026, 11, 23), dt.date(2026, 12, 31))", "dt.date(2026, 11, 23), dt.date(2027, 1, 29))")
P
for r in oms bot score; do echo "$r $(git -C $r rev-parse HEAD)"; done
