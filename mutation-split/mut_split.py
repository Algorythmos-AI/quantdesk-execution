"""Throwaway: the repository's own mutation test, split over several machines. Nothing is left out and nothing is lowered:
mutmut itself makes the mutants, runs the tests and gives the verdicts, and scripts/mutation_gate.py does the sum.

    mut_split.py plan  <dir>                         make the mutants, run the whole suite once, write the plan
    mut_split.py part  <plan dir> <part> <parts> <dir>   test this part's mutants
    mut_split.py sum   <plan dir> <parts dir> <parts>    add up; red unless every mutant has exactly one verdict

Run from the root of a clean checkout of the commit under test.
"""
from __future__ import annotations

import json, os, re, signal, subprocess, sys, tempfile, time
from collections import Counter
from pathlib import Path

LIMIT_S = int(os.environ.get("PART_LIMIT_S", "18600"))
MUTMUT = str(Path(sys.executable).with_name("mutmut"))
LINE = re.compile(r"^    (\S+): (.+?)\s*$")


def commit() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()


def assign(plan: dict, parts: int) -> list[list[str]]:
    """Every name in exactly one part: the names, the slowest first, are dealt out in turn."""
    names = [m["name"] for m in sorted(plan["mutants"], key=lambda m: (-m["worst_s"], m["name"]))]
    return [names[i::parts] for i in range(parts)]


def plan(out: Path) -> int:
    """The first half of `mutmut run`, call for call (mutmut 3.9.0, __main__._run), up to the timing of the whole suite."""
    import mutmut.__main__ as m
    from mutmut.configuration import config, get_mutants_dir

    m.set_mutant_under_test("mutant_generation")
    if config().type_check_command:
        raise SystemExit("a type-check filter is configured: this split does not know it")
    n = os.cpu_count() or 4
    t0 = time.time()
    get_mutants_dir().mkdir(exist_ok=True)
    with m.CatchOutput(spinner_title="Generating mutants"):
        m.copy_src_dir()
        m.copy_also_copy_files()
        m.setup_source_paths()
        m.store_lines_covered_by_tests()
        m.create_mutants(n)
    t1 = time.time()
    m.collect_or_load_stats(m.get_mutant_runner(n), mutants_caught_by_type_checker={}, apply_config_invalidation=True)
    t2 = time.time()
    mutants, by_path = m.collect_source_file_mutation_data(mutant_names=())
    m._check_test_to_mutant_associations(by_path)
    rows = [{"name": name, "file": str(data.path), "worst_s": round(m.estimated_worst_case_time(name), 3)} for data, name, _ in mutants]
    if not rows or len({r["name"] for r in rows}) != len(rows):
        raise SystemExit(f"no mutants, or a name twice: {len(rows)} rows")
    out.mkdir(parents=True, exist_ok=True)
    (out / "plan.json").write_text(json.dumps({"commit": commit(), "mutants": rows}), encoding="utf-8")
    (out / "mutmut-stats.json").write_bytes((get_mutants_dir() / "mutmut-stats.json").read_bytes())
    print(f"\nPLAN {commit()}: {len(rows)} mutants in {len(by_path)} files, made in {t1 - t0:.0f} s; the whole suite once {t2 - t1:.0f} s; "
          f"{sum(1 for r in rows if not r['worst_s'])} without a timed test; if all survived {sum(r['worst_s'] for r in rows) / 3600:.0f} h of one core")
    return 0


def part(plan_dir: Path, i: int, parts: int, out: Path) -> int:
    p = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
    if p["commit"] != commit():
        raise SystemExit(f"the plan is of {p['commit']}, this is {commit()}")
    mine = assign(p, parts)[i]
    print(f"PART {i} of {parts}: {len(mine)} of {len(p['mutants'])} mutants", flush=True)
    Path("mutants").mkdir()
    Path("mutants/mutmut-stats.json").write_bytes((plan_dir / "mutmut-stats.json").read_bytes())
    t0 = time.time()
    proc, cut = subprocess.Popen([MUTMUT, "run", *mine]), False
    try:
        rc = proc.wait(timeout=LIMIT_S)
    except subprocess.TimeoutExpired:  # keep the verdicts that are there; the rest stays "not checked" and makes the sum red
        cut = True
        proc.send_signal(signal.SIGINT)
        try:
            rc = proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = proc.wait()
    listing = subprocess.run([MUTMUT, "results", "--all", "true"], capture_output=True, text=True, check=False)
    found = [m.groups() for m in map(LINE.match, listing.stdout.splitlines()) if m]
    status = dict(found)
    same = len(found) == len(status) and set(status) == {m["name"] for m in p["mutants"]}
    verdicts = {n: status.get(n, "not checked") for n in mine}
    out.mkdir(parents=True, exist_ok=True)
    (out / f"part-{i}.json").write_text(json.dumps({"commit": commit(), "part": i, "parts": parts, "made": len(found), "same_names": same,
                                                    "exit": rc, "cut": cut, "verdicts": verdicts}), encoding="utf-8")
    counts = Counter(verdicts.values())
    print(f"\nPART {i} of {parts}: {dict(counts)}; mutmut's exit {rc}{', cut at the time limit' if cut else ''}; "
          f"{len(found)} mutants made here, the same names as the plan: {same}; {time.time() - t0:.0f} s")
    if not found:
        print(listing.stderr[-2000:])
    return 0 if rc == 0 and same and not cut and "not checked" not in counts else 1


def add_up(plan_dir: Path, parts_dir: Path, parts: int) -> int:
    red: list[str] = []
    if not (plan_dir / "plan.json").exists():
        print("RED: no plan, so no mutant was tested; see the job `plan`")
        return 1
    p = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
    file_of = {m["name"]: m["file"] for m in p["mutants"]}
    if p["commit"] != commit():
        red.append(f"the plan is of {p['commit']}, this is {commit()}")
    verdict: dict[str, str] = {}
    tested = 0
    for i, want in enumerate(assign(p, parts)):
        f = parts_dir / f"part-{i}.json"
        if not f.exists():
            red.append(f"part {i} is missing ({len(want)} mutants)")
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        if (d["commit"], d["part"], d["parts"]) != (p["commit"], i, parts):
            red.append(f"part {i} is of another commit or split")
        if d["made"] != len(file_of) or not d["same_names"]:
            red.append(f"part {i} made {d['made']} mutants, the plan {len(file_of)}, or other names")
        if d["exit"] or d["cut"]:
            red.append(f"part {i}: mutmut's exit {d['exit']}, cut at the time limit {d['cut']}")
        if sorted(d["verdicts"]) != sorted(want):
            red.append(f"part {i} did not test the mutants that are its own")
        twice = verdict.keys() & d["verdicts"].keys()
        if twice:
            red.append(f"part {i}: {len(twice)} mutants also in another part")
        tested += len(d["verdicts"])
        verdict.update(d["verdicts"])
    if parts_dir.is_dir() and (extra := {f.name for f in parts_dir.glob("*.json")} - {f"part-{i}.json" for i in range(parts)}):
        red.append(f"files of no known part: {sorted(extra)}")
    full = {n: verdict.get(n, "not checked") for n in file_of}
    counts = Counter(full.values())
    if tested != len(file_of) or verdict.keys() != file_of.keys():
        red.append(f"the parts' total is {tested}, {len(file_of)} mutants were made")
    if counts["not checked"]:
        red.append(f"{counts['not checked']} mutants not checked")
    unknown = {s for s in counts if s not in ("killed", "survived", "timeout", "suspicious", "no tests", "skipped", "not checked", "segfault")}
    if unknown:
        red.append(f"verdicts that the gate does not count: {sorted(unknown)}")

    for word in sorted(set(counts) - {"killed", "not checked"}):
        print(f"\n{word}: {counts[word]}")
        print("\n".join(f"    {n}: {word}" for n in sorted(full) if full[n] == word))
    print("\nper file: killed and timeout / checked")
    for file in sorted(set(file_of.values())):
        c = Counter(full[n] for n in file_of if file_of[n] == file)
        total = sum(v for k, v in c.items() if k not in ("skipped", "not checked"))
        good = c["killed"] + c["timeout"]
        print(f"    {100 * good / total if total else 0:5.1f}%  {good:5d}/{total:<5d}  {file}  {dict(c)}")
    print(f"\nmade {len(file_of)}; tested in the {parts} parts {tested}; commit {p['commit']}")

    # The repository's own gate does the sum: it asks `mutmut results --all true`, and here that prints the parts put together.
    with tempfile.TemporaryDirectory() as tmp:
        lines = Path(tmp) / "all.txt"
        lines.write_text("".join(f"    {n}: {s}\n" for n, s in full.items()), encoding="utf-8")
        stub = Path(tmp) / "mutmut"
        stub.write_text(f'#!/bin/sh\n[ "$*" = "results --all true" ] || exit 9\ncat "{lines}"\n', encoding="utf-8")
        stub.chmod(0o755)
        gate = subprocess.run([sys.executable, "scripts/mutation_gate.py", "--min", "80"], capture_output=True, text=True, check=False,
                              env={**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}"})
    print(gate.stdout.strip() or gate.stderr.strip())
    if gate.returncode:
        red.append(f"the gate's exit code is {gate.returncode}")
    print("\n".join(f"RED: {r}" for r in red) if red else "GREEN: every mutant has exactly one verdict, and the gate passes")
    return 1 if red else 0


if __name__ == "__main__":
    what, *a = sys.argv[1:]
    if what == "plan":
        raise SystemExit(plan(Path(a[0]).resolve()))
    if what == "part":
        raise SystemExit(part(Path(a[0]).resolve(), int(a[1]), int(a[2]), Path(a[3]).resolve()))
    raise SystemExit(add_up(Path(a[0]).resolve(), Path(a[1]).resolve(), int(a[2])))
