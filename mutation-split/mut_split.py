"""Throwaway: the repository's own mutation test, split over several machines. Nothing is left out and nothing is lowered:
mutmut itself makes the mutants, runs the tests and gives the verdicts, and scripts/mutation_gate.py does the sum.

    mut_split.py plan  <dir>                         make the mutants, run the whole suite once, write the plan
    mut_split.py part  <plan dir> <part> <parts> <dir>   test this part's mutants
    mut_split.py sum   <plan dir> <parts dir> <parts> [<base>]   add up; red unless every mutant has exactly one verdict;
                                                     and what the survivors in lines that are not in <base> change

    mut_split.py rest  <plan dir> <earlier dir> <dir>  the plan again, with only the mutants that no earlier part has a verdict of

EARLIER=<dir> for `sum`: the part files of the runs before, <dir>/<run>/part-*.json. Their verdicts count, each mutant once.
Run from the root of a clean checkout of the commit under test.
"""
from __future__ import annotations

import json, os, re, signal, subprocess, sys, tempfile, time
from collections import Counter
from pathlib import Path

LIMIT_S = int(os.environ.get("PART_LIMIT_S", "18600"))
MUTMUT = str(Path(sys.executable).with_name("mutmut"))
GATE_WORDS = ("killed", "timeout", "survived", "suspicious", "segfault", "no tests", "skipped", "not checked")
# The rules that are read by name: a survivor belongs to the first one whose words stand in its file, its function or its changed line.
NAMED = ("told", "held", "unpriced", "result_unknown", "price_fills")
RULES = (("database_lost", r"database_lost|DatabaseLost"),
         ("the price rule", r"\b(told|held|unpriced|result_unknown|price_fills)\b"),
         ("the first stop", r"no_view_since|_bought_since_view|\bhas_row\b|first_stop"),
         ("the kill cure", r"/kill/|risk/standing\.py|\bkill|own_flatten"))
LAST = ("risk/trade_watch.py", "outbox/journal.py", "risk/own_flatten.py", "risk/loose_stock.py", "risk/bare_times.py", "reconcile/deliveries.py", "reconcile/eod.py")
LINE = re.compile(r"^    (\S+): (.+?)\s*$")


def commit() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()


def assign(plan: dict, parts: int) -> list[list[str]]:
    """Every name in exactly one part: the names, the slowest first, are dealt out in turn."""
    only = set(plan["only"]) if "only" in plan else None
    names = [m["name"] for m in sorted(plan["mutants"], key=lambda m: (-m["worst_s"], m["name"])) if only is None or m["name"] in only]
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
    rows = [{"name": name, "file": str(data.path), "worst_s": round(m.estimated_worst_case_time(name), 3),
             "lines": [span.start_line, span.end_line] if (span := data.source_span_by_key.get(name)) else None} for data, name, _ in mutants]
    if not rows or len({r["name"] for r in rows}) != len(rows):
        raise SystemExit(f"no mutants, or a name twice: {len(rows)} rows")
    out.mkdir(parents=True, exist_ok=True)
    (out / "plan.json").write_text(json.dumps({"commit": commit(), "mutants": rows}), encoding="utf-8")
    (out / "mutmut-stats.json").write_bytes((get_mutants_dir() / "mutmut-stats.json").read_bytes())
    print(f"\nPLAN {commit()}: {len(rows)} mutants in {len(by_path)} files, made in {t1 - t0:.0f} s; the whole suite once {t2 - t1:.0f} s; "
          f"{sum(1 for r in rows if not r['worst_s'])} without a timed test; if all survived {sum(r['worst_s'] for r in rows) / 3600:.0f} h of one core")
    return 0


def earlier(p: dict, where: Path) -> tuple[dict[str, str], dict[str, list[str]], list[str]]:
    """The verdicts of the runs before, cut parts too; what does not fit is named, and nothing of that file is taken."""
    made = {m["name"] for m in p["mutants"]}
    verdict: dict[str, str] = {}
    change: dict[str, list[str]] = {}
    wrong: list[str] = []
    files = sorted(where.rglob("part-*.json"))
    if not files:
        wrong.append(f"no earlier part in {where}")
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        here = {n: v for n, v in d["verdicts"].items() if v != "not checked"}
        if d["commit"] != p["commit"] or not d["same_names"] or d["made"] != len(made) or not d["verdicts"].keys() <= made:
            wrong.append(f"earlier {f.parent.name}/{f.name}: another commit or other mutants")
        elif verdict.keys() & here.keys():
            wrong.append(f"earlier {f.parent.name}/{f.name}: mutants that already had a verdict")
        else:
            verdict.update(here)
            change.update(d.get("change", {}))
        print(f"earlier {f.parent.name}/{f.name}: {len(here)} verdicts, {len(d['verdicts']) - len(here)} without, cut {d['cut']}, exit {d['exit']}")
    return verdict, change, wrong


def rest(plan_dir: Path, where: Path, out: Path) -> int:
    p = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
    p.pop("only", None)
    if p["commit"] != commit():
        raise SystemExit(f"the plan is of {p['commit']}, this is {commit()}")
    done, _, wrong = earlier(p, where)
    if wrong:
        raise SystemExit("\n".join(wrong))
    left_all = {m["name"]: m["file"] for m in p["mutants"] if m["name"] not in done}
    p["only"] = sorted(n for n, f in left_all.items() if not f.endswith(LAST))  # the files that decide something first
    print(f"LATER: {len(left_all) - len(p['only'])} mutants in files that only write pages or records are left for another run")
    if not p["only"]:
        raise SystemExit("nothing is left: every mutant has a verdict")
    out.mkdir(parents=True, exist_ok=True)
    (out / "plan.json").write_text(json.dumps(p), encoding="utf-8")
    (out / "mutmut-stats.json").write_bytes((plan_dir / "mutmut-stats.json").read_bytes())
    left = [m["worst_s"] for m in p["mutants"] if m["name"] in set(p["only"])] if len(p["only"]) < 50 else None
    print(f"REST: {len(done)} have a verdict, {len(p['only'])} have none" + (f", worst {max(left):.0f} s" if left else ""))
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
    change = {}
    for n in (n for n, v in verdicts.items() if v not in ("killed", "not checked")):
        shown = subprocess.run([MUTMUT, "show", n], capture_output=True, text=True, check=False)
        change[n] = [x for x in shown.stdout.splitlines() if x[:1] in "+-" and x[:3] not in ("+++", "---")]
    out.mkdir(parents=True, exist_ok=True)
    (out / f"part-{i}.json").write_text(json.dumps({"commit": commit(), "part": i, "parts": parts, "made": len(found), "same_names": same,
                                                    "exit": rc, "cut": cut, "verdicts": verdicts, "change": change}), encoding="utf-8")
    counts = Counter(verdicts.values())
    print(f"\nPART {i} of {parts}: {dict(counts)}; mutmut's exit {rc}{', cut at the time limit' if cut else ''}; "
          f"{len(found)} mutants made here, the same names as the plan: {same}; {time.time() - t0:.0f} s")
    if not found:
        print(listing.stderr[-2000:])
    return 0 if rc == 0 and same and not cut and "not checked" not in counts else 1


def function(name: str) -> str:
    """mod.x_name__mutmut_3 -> name; mod.x(sep)Class(sep)name__mutmut_3 -> Class.name (sep is mutmut's own letter)."""
    key = name.rpartition("__mutmut_")[0].rpartition(".")[2]
    return ".".join(key.split("\u01c1")[1:]) if "\u01c1" in key else key.removeprefix("x_")


def new_code(p: dict, full: dict[str, str], change: dict[str, list[str]], base: str) -> None:
    """The mutants left alive in lines that <base> does not have, under the rule they belong to: what each one changes."""
    def git(*a: str) -> str:
        return subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout

    old, blame = set(git("rev-list", base).split()), {}
    groups: dict[str, list[str]] = {}
    alive = [m for m in p["mutants"] if full[m["name"]] not in ("killed", "not checked")]
    unplaced = 0
    for m in sorted(alive, key=lambda m: (m["file"], m["lines"] or [0, 0], m["name"])):
        if m["file"] not in blame:
            rows = [x.split() for x in git("blame", "-s", "-l", "--root", "HEAD", "--", m["file"]).splitlines()]
            blame[m["file"]] = [x[0].lstrip("^") for x in rows]
        if not m["lines"]:
            unplaced += 1
            continue
        fresh = [c for c in blame[m["file"]][m["lines"][0] - 1:m["lines"][1]] if c not in old]
        if not fresh:
            continue
        diff = change.get(m["name"], [])
        minus, plus = (" ".join(x[1:].strip() for x in diff if x[0] == sign) for sign in "-+")
        text = f"{m['file']} {function(m['name'])} {minus}"
        rule = next((r for r, words in RULES if re.search(words, text)), "other new code")
        groups.setdefault(rule, []).append(
            f"  {full[m['name']]}: {m['file']}:{m['lines'][0]} {function(m['name'])} ({m['name'].rpartition('_')[2]}), from \"{git('log', '-1', '--format=%s', fresh[0]).strip()[:70]}\"\n"
            f"      - {minus or '(not shown)'}\n      + {plus or '(nothing)'}")
    print(f"\nNEW CODE: mutants not killed (timeouts too) in lines that {base[:7]} does not have: {sum(map(len, groups.values()))} of {len(alive)} not killed in all")
    if unplaced:
        print(f"  {unplaced} have no line and are not placed: look for them in the lists above")
    for rule in [*(r for r, _ in RULES), "other new code"]:
        print(f"\n{rule}: {len(groups.get(rule, []))}")
        print("\n".join(groups.get(rule, [])))
    print("\nmutants made in the functions of the price rule (mutmut makes none in a property, so 0 there is no proof):")
    for word in NAMED:
        c = Counter(full[m["name"]] for m in p["mutants"] if function(m["name"]).rpartition(".")[2] == word and "/oms/" in m["file"])
        print(f"  {word}: {sum(c.values())} {dict(c)}")


def add_up(plan_dir: Path, parts_dir: Path, parts: int, base: str) -> int:
    red: list[str] = []
    if not (plan_dir / "plan.json").exists():
        print("RED: no plan, so no mutant was tested; see the job `plan`")
        return 1
    p = json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
    file_of = {m["name"]: m["file"] for m in p["mutants"]}
    if p["commit"] != commit():
        red.append(f"the plan is of {p['commit']}, this is {commit()}")
    verdict: dict[str, str] = {}
    change: dict[str, list[str]] = {}
    tested = 0
    if os.environ.get("EARLIER"):
        verdict, change, wrong = earlier(p, Path(os.environ["EARLIER"]))
        red += wrong
        tested = len(verdict)
        if "only" not in p or verdict.keys() & set(p["only"]) or len(verdict) + len(p["only"]) != len(file_of):
            red.append("the earlier verdicts and this run's mutants do not make the whole, each once")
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
        change.update(d.get("change", {}))
    if parts_dir.is_dir() and (extra := {f.name for f in parts_dir.glob("*.json")} - {f"part-{i}.json" for i in range(parts)}):
        red.append(f"files of no known part: {sorted(extra)}")
    full = {n: verdict.get(n, "not checked") for n in file_of}
    counts = Counter(full.values())
    if tested != len(file_of) or verdict.keys() != file_of.keys():
        red.append(f"the parts' total is {tested}, {len(file_of)} mutants were made")
    if counts["not checked"]:
        red.append(f"{counts['not checked']} mutants not checked")
    unknown = {s for s in counts if s not in GATE_WORDS}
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
    if base:
        new_code(p, full, change, base)
    checked = sum(v for k, v in counts.items() if k not in ("skipped", "not checked"))
    print("\nNUMBERS " + ", ".join(f"{w} {counts[w]}" for w in GATE_WORDS) + f"; score without the timeouts "
          f"{100 * counts['killed'] / checked if checked else 0:.2f}%, with them {100 * (counts['killed'] + counts['timeout']) / checked if checked else 0:.2f}%")
    print(f"made {len(file_of)}; tested in the {parts} parts {tested}; commit {p['commit']}")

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
    if what == "rest":
        raise SystemExit(rest(Path(a[0]).resolve(), Path(a[1]).resolve(), Path(a[2]).resolve()))
    if what == "part":
        raise SystemExit(part(Path(a[0]).resolve(), int(a[1]), int(a[2]), Path(a[3]).resolve()))
    raise SystemExit(add_up(Path(a[0]).resolve(), Path(a[1]).resolve(), int(a[2]), a[3] if len(a) > 3 else ""))
