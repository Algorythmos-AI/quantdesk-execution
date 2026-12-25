"""Throwaway: one part of the red/green proof. rg_shard.py <part> <parts>: entries part, part+parts, ... of scripts/red_green.py.
Each guard is broken, its test must fail by an assertion or an error of the code, the source is restored, the test must pass."""
from __future__ import annotations

import json, os, re, subprocess, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import red_green as rg  # noqa: E402



def parses(text: str) -> bool:
    try:
        compile(text, "edit", "exec")
    except SyntaxError:
        return False
    return True


part, parts = int(sys.argv[1]), int(sys.argv[2])


def run(test: str) -> tuple[str, str]:
    try:
        p = subprocess.run([sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", f"tests/{test}"], cwd=rg.ROOT,
                           capture_output=True, text=True, timeout=600, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    except subprocess.TimeoutExpired:
        return "timeout", ""
    if p.returncode == 0:
        return "passed", ""
    if p.returncode in (4, 5):
        return "norun", p.stdout[-600:]
    names = re.findall(r"^E\s+([\w.]+(?:Error|Exception|Failed|Exit))\b", p.stdout, re.M)
    if re.search(r"^ERROR ", p.stdout, re.M) and not re.search(r"^FAILED ", p.stdout, re.M):
        return "error:" + (names[-1] if names else "?"), p.stdout[-600:]
    return "failed:" + (names[-1] if names else "assert"), p.stdout[-600:]


bad, green, n = [], {}, 0
for i, brk in enumerate(rg.BREAKS):
    if i % parts != part:
        continue
    n += 1
    f = rg.SRC / brk.file
    orig = f.read_text(encoding="utf-8")
    new, red, t0, tail = orig, "", time.time(), ""
    for old, rep in brk.edits:
        if old not in new:
            red = "MISSING EDIT"
            break
        new = new.replace(old, rep, 1)
    if not red and not parses(new):
        red = "DOES NOT PARSE"
    if not red:
        try:
            f.write_text(new, encoding="utf-8")
            red, tail = run(brk.test)
        finally:
            f.write_text(orig, encoding="utf-8")
    if brk.test not in green:
        green[brk.test] = run(brk.test)
    g = green[brk.test][0]
    ok = red.startswith("failed") and g == "passed"
    print(json.dumps({"i": i, "ok": ok, "item": brk.item, "red": red, "green": g, "s": round(time.time() - t0, 1), "test": brk.test, "what": brk.what}), flush=True)
    if not ok:
        bad.append(i)
        print("TAIL", (tail or green[brk.test][1]).replace("\n", "\nTAIL "), flush=True)
clean = subprocess.run(["git", "diff", "--quiet", "--", "src"], cwd=rg.ROOT, check=False).returncode == 0
print(f"PART {part}/{parts}: {n} entries, {len(bad)} bad {bad}, source clean {clean}")
raise SystemExit(0 if clean and not bad else 1)
