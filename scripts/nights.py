"""nights.py <n>: runs job n of scripts/nights.txt. A line is `<commit>|<command after python>|<file it writes, or ->`."""

import os
import pathlib
import shutil
import subprocess
import sys

root = pathlib.Path.cwd()
line = (root / "scripts/nights.txt").read_text().splitlines()[int(sys.argv[1])]
commit, command, out = line.split("|")
tree = root.parent / "tree"
subprocess.run(["git", "worktree", "add", "-q", "--detach", str(tree), commit], check=True)
for f in (root / "scripts/nights").iterdir():
    shutil.copy(f, tree / "tests" / f.name)
env = {**os.environ, "PYTHONPATH": "src:tests", "PYTHONDONTWRITEBYTECODE": "1"}
words = command.split()
while "=" in words[0]:
    k, v = words.pop(0).split("=", 1)
    env[k] = v
print("JOB", line, flush=True)
p = subprocess.run([str(root / ".venv/bin/python"), "-B", *words], cwd=tree, env=env)
if out != "-" and (tree / out).exists():
    print("FILE", out)
    print((tree / out).read_text())
    print("END", out)
sys.exit(p.returncode)
