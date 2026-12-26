"""run.py <n>: lines n, n + N, n + 2N, ... of jobs.txt (N machines), side by side, each `<commit>|<command after python>` in its own worktree."""

import os
import pathlib
import shutil
import subprocess
import sys

root = pathlib.Path.cwd()
lines = (root / "tests/one_lot/jobs.txt").read_text().splitlines()
machines = -(-len(lines) // 4)
running = []
for i in range(int(sys.argv[1]), len(lines), machines):
    commit, command = lines[i].split("|")
    tree = root.parent / f"tree{i}"
    subprocess.run(["git", "worktree", "add", "-q", "--detach", str(tree), commit], check=True)
    for f in (root / "tests/one_lot").glob("*.py"):
        shutil.copy(f, tree / "tests" / f.name)
    env = {**os.environ, "PYTHONHASHSEED": "0", "PYTHONPATH": "src:tests", "PYTHONDONTWRITEBYTECODE": "1"}
    git = ["git", "-C", str(tree)]
    dirty = subprocess.check_output([*git, "status", "--porcelain", "--", "src"], text=True).strip()
    seen = subprocess.check_output([*git, "rev-parse", "HEAD:src"], text=True).strip() + ("-CHANGED" if dirty else "")
    env["SRC_SEEN"] = f"{seen} tree{i}"
    words = command.split()
    if "botnights" in command or "twoday" in command:  # the bot beside it: its own `tests` package first
        env["PYTHONPATH"] = f"{root.parent}/oc/src:{root.parent}/oc:src:tests"
    while "=" in words[0]:
        k, v = words.pop(0).split("=", 1)
        env[k] = v
    log = (tree / "log.txt").open("w")
    p = subprocess.Popen([str(root / ".venv/bin/python"), "-B", *words], cwd=tree, env=env, stdout=log, stderr=subprocess.STDOUT)
    running.append((lines[i], tree, p))
bad = 0
for line, tree, p in running:
    code = p.wait()
    bad |= code != 0
    print(f"JOB {line} -> {code}")
    print((tree / "log.txt").read_text())
    if (tree / "n.json").exists():
        print("FILE\n" + (tree / "n.json").read_text())
    print("ENDJOB", flush=True)
sys.exit(int(bad))
