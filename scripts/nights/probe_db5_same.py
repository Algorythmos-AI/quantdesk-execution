"""Does a wrong edit that no near test catches change anything at all in random nights?

probe_db5_same.py <i,j,...> [<nights of a kind>]: numbers of probe_db5_mutants.py. Each kind of night is run with the
source as it is and with the edit; printed are the nights that differ and the time with neither a stop nor a sell."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from probe_db5_mutants import MU

HERE, N = Path.cwd(), sys.argv[2] if len(sys.argv) > 2 else "300"
KINDS = (("out", {}), ("out", {"VIEW": "1"}), ("out", {"ONE": "1", "CLEAN": "1"}), ("tight", {}))
tree = Path(tempfile.mkdtemp()) / "tree"
shutil.copytree(HERE, tree, ignore=shutil.ignore_patterns(".git", ".venv", "__pycache__"))


def run(kind):
    mode, more = kind
    env = {k: v for k, v in os.environ.items() if k not in ("ONE", "CLEAN", "RATE", "VIEW")}
    env |= {"PYTHONPATH": "src:tests", "PYTHONDONTWRITEBYTECODE": "1", **more}
    p = subprocess.run(
        [sys.executable, "-B", "tests/probe_db4_nights.py", "0", N, mode, "same.txt"],
        cwd=tree, env=env, capture_output=True, text=True,
    )  # fmt: skip
    assert str(tree.resolve()) in str(Path(p.stderr.split("\n")[0]).resolve()), p.stderr[-500:]
    return {x.split()[0]: x.split() for x in (tree / "same.txt").read_text().splitlines()}


def num(x, k):
    return float(x[x.index(k) + 1]) if k in x else 0.0


as_it_is = [run(k) for k in KINDS]
for i in map(int, sys.argv[1].split(",")):
    if MU[i] is None:
        continue
    f, old, new = MU[i]
    p = tree / "src/quantdesk_execution" / f
    s = p.read_text()
    if old not in s:
        print(i, f, "NOT FOUND", flush=True)
        continue
    p.write_text(s.replace(old, new, 1))
    try:
        for kind, a in zip(KINDS, as_it_is, strict=True):
            b = run(kind)
            d = [n for n in a if a[n] != b[n]]
            worse = sorted(((num(b[n], "maxbare") - num(a[n], "maxbare"), n) for n in d), reverse=True)[:3]
            sums = [f"{k} {sum(num(x, k) for x in a.values()):.0f}->{sum(num(x, k) for x in b.values()):.0f}" for k in ("bare", "over")]
            longest = max(num(x, "maxbare") for x in a.values()), max(num(x, "maxbare") for x in b.values())
            errors = sum("ERR" in x for x in b.values())
            print(
                i, f, kind[0], *kind[1], "differ", len(d), "of", len(a), *sums, "longest", longest, "errors", errors,
                "grew most", [(round(g, 1), n) for g, n in worse], flush=True,
            )  # fmt: skip
    finally:
        p.write_text(s)
