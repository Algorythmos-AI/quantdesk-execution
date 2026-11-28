"""The mutation threshold for CI (mutmut has no threshold flag of its own). Reads `mutmut results` and fails when
the killed share of mutants is below the threshold (default 80 %). Never run on the Mac (brief rule 7).

    mutmut run; python scripts/mutation_gate.py [--min 80]
"""

from __future__ import annotations

import re
import subprocess
import sys


def main(argv: list[str]) -> int:
    floor = float(argv[argv.index("--min") + 1]) if "--min" in argv else 80.0
    out = subprocess.run(["mutmut", "results", "--all", "true"], capture_output=True, text=True, check=False).stdout
    counts: dict[str, int] = {}
    for line in out.splitlines():
        m = re.search(r":\s*(killed|survived|timeout|suspicious|no tests|skipped|not checked|segfault)\s*$", line)
        if m:
            counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    total = sum(v for k, v in counts.items() if k not in ("skipped", "not checked"))
    killed = counts.get("killed", 0) + counts.get("timeout", 0)
    score = 100.0 * killed / total if total else 0.0
    print(f"mutation score {score:.1f}% ({killed}/{total}); threshold {floor:.0f}%; {counts}")
    return 0 if total and score >= floor else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
