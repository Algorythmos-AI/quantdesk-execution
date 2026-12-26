"""QP: every page code `src` can raise is on exactly one list of `quiet`: it rings in the quiet hours (`RINGS`), or it is
silent, with one word why (`SILENT`, `SILENT_FAMILIES`). A code on neither rings as a listed one does, so one that comes
in with another branch, undecided, costs a noise. These tests fail then, and name it.

The codes are read from the source, not from what the tests happen to raise. A page is a call of a function named
`page`, or of any function that hands one of its own parameters on to such a call (`_page_once`, `_condition`,
`_tpage`, `note_once`, `feed_page`, and one added tomorrow). Its code is worked out from the text: a literal, a
constant, both sides of an `if`, a local name, the `code` of an exception (then: of every exception class here), a
latch's `LATCH_<KIND>` (then: every kind). A code that cannot be worked out fails too, until its place is in PLACES.
There are ways to raise a page that this does not see (a code out of a dict, `getattr`, `*args`, a lambda): that is why
a code on neither list rings."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

import quantdesk_execution
from quantdesk_execution.quiet import RINGS, SILENT, SILENT_FAMILIES, listed

SRC = Path(__file__).resolve().parents[2] / "src" / "quantdesk_execution"


def mutmut_s_copy(package: Path) -> bool:
    """The mutation job runs the tests on `mutants/src`, where each function stands many times, once for each edit, and
    is given away as a value: no source anyone wrote, so what reads the text says nothing there."""
    return package.parts[-3:-1] == ("mutants", "src")


reads_the_source = pytest.mark.skipif(
    mutmut_s_copy(Path(quantdesk_execution.__file__).resolve().parent),
    reason="mutmut's copy of the source: the normal suite reads the real one",
)

# where a code cannot be worked out from the text, and why that is right
PLACES = {
    ("__main__.py", "account_refused", "code"): "the policy's reasons: the process refuses to start, and sends nothing",
    ("jobs.py", "_eod_reconcile", "code"): "the policy's reasons, as the service pages them at its start",
    ("gateway.py", "_reconcile", "c"): "reconcile's findings: each is taken where `rep.codes` gets it",
}
# takes a page function by position, and keeps it under a name of KEPT_AS
TAKES_PAGE = {"KillController", "DisarmReports"}
KEPT_AS = ("page", "page_once")


class Pages:
    """The page codes of a source tree: `codes` (and where), `families`, and the places it could not work out."""

    def __init__(self, root: Path) -> None:
        self.trees = {p.relative_to(root).as_posix(): ast.parse(p.read_text("utf-8")) for p in root.rglob("*.py")}
        self.consts: dict[str, set[str]] = {}
        self.kinds: set[str] = set()
        self.errors: set[str] = set()
        for tree in self.trees.values():
            self._names(tree)
        self.calls = [(f, fn, c) for f, tree in self.trees.items() for fn, c in _calls(tree, None)]
        self.sinks = dict.fromkeys(KEPT_AS, 0)  # the function's name -> which of its arguments is the code
        self.numbers = {  # a function that only puts a number after the code it is given: `return f"{code}_{n}"`
            fn.name: [p.arg for p in fn.args.args if p.arg != "self"].index(names[0])
            for tree in self.trees.values()
            for fn in ast.walk(tree)
            if isinstance(fn, ast.FunctionDef) and (names := _returned(fn))
        }
        self.codes: dict[str, set[str]] = {}
        self.families: set[str] = set()
        self.unknown: set[tuple[str, str, str]] = set()
        while self._more_sinks():
            pass
        self.handed_on = sorted(self._handed_on())
        for f, fn, c in self.calls:
            name = _called(c)
            if name in self.sinks and (a := _arg(c, self.sinks[name])) is not None:
                self._take(f, fn, a)
            if name == "append" and ast.unparse(c.func) == "rep.codes.append":  # reconcile's findings: `_reconcile`
                self._take(f, fn, c.args[0])

    def _names(self, tree: ast.Module) -> None:
        for n in tree.body:
            to, value = _assigned(n)
            if to and isinstance(value, ast.Constant) and isinstance(value.value, str):
                self.consts.setdefault(to, set()).add(value.value)
            if to in ("KINDS", "STANDING") and isinstance(value, ast.Tuple):
                self.kinds |= {str(e.value) for e in value.elts if isinstance(e, ast.Constant)}
            if isinstance(n, ast.ClassDef):
                for x in n.body:
                    to, value = _assigned(x)
                    if to == "code" and isinstance(value, ast.Constant) and value.value:
                        self.errors.add(str(value.value))

    def _more_sinks(self) -> bool:
        found = False
        for tree in self.trees.values():  # kept under another name: `self._page = page`
            for n in ast.walk(tree):
                for to, v in _pairs(n) if isinstance(n, ast.Assign) else ():
                    kept = isinstance(to, ast.Attribute) and isinstance(v, ast.Name) and v.id == "page"
                    if kept and isinstance(to, ast.Attribute) and to.attr not in self.sinks:
                        self.sinks[to.attr], found = 0, True
        for _, fn, c in self.calls:
            name = _called(c)
            if fn is None or name not in self.sinks or (a := _arg(c, self.sinks[name])) is None:
                continue
            params = [p.arg for p in fn.args.args if p.arg not in ("self", "cls")]
            given = [n for n in _given(a, self.numbers) if n in params]
            if given and fn.name not in self.sinks:
                self.sinks[fn.name], found = params.index(given[0]), True
        return found

    def _handed_on(self) -> Iterator[str]:
        """A page function given away as a value, other than as `page=`: what it is called by there is not followed.
        And core's pager asked past `runtime.Pages`."""
        for f, tree in self.trees.items():
            fine = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
            fine |= {id(k.value) for k in ast.walk(tree) if isinstance(k, ast.keyword) and k.arg == "page"}
            for n in ast.walk(tree):
                if isinstance(n, ast.Assign):
                    fine |= {id(v) for to, v in _pairs(n) if isinstance(to, ast.Attribute) and to.attr in self.sinks}
            fine |= {
                id(x) for c in ast.walk(tree) if isinstance(c, ast.Call) and _called(c) in TAKES_PAGE for x in c.args
            }
            for fn in ast.walk(tree):  # a parameter named as a page function is one
                if isinstance(fn, ast.FunctionDef):
                    given = {a.arg for a in [*fn.args.args, *fn.args.kwonlyargs]} & self.sinks.keys()
                    for n in ast.walk(fn):
                        if isinstance(n, ast.Name) and n.id in given and id(n) not in fine:
                            yield f"{f} {n.id}"
            for n in ast.walk(tree):
                name = n.attr if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load) else ""
                if name in self.sinks and id(n) not in fine:
                    yield f"{f} {ast.unparse(n)}"
                if isinstance(n, ast.Call) and _called(n) == "fire" and f != "runtime.py":
                    yield f"{f} {ast.unparse(n.func)}"

    def _take(self, f: str, fn: ast.FunctionDef | None, a: ast.expr) -> None:
        where = fn.name if fn is not None else ""
        if fn is not None and where in self.sinks and set(_given(a, self.numbers)) & {p.arg for p in fn.args.args}:
            return  # its callers' codes: each is taken at its own call
        got = self._values(fn, a, 0)
        if got is None:
            self.unknown.add((f, where, ast.unparse(a)))
            return
        for code in got:
            if code.endswith("*"):
                self.families.add(code[:-1])
            else:
                self.codes.setdefault(code, set()).add(f"{f}:{a.lineno}")

    def _values(self, fn: ast.FunctionDef | None, a: ast.expr, depth: int) -> set[str] | None:
        """Every code `a` can be; `PREFIX_*` for a fixed beginning; None when it cannot be told."""
        if depth > 6:
            return None
        if isinstance(a, ast.Constant):
            return {a.value} if isinstance(a.value, str) else set()
        if isinstance(a, ast.IfExp):
            return self._all(fn, [a.body, a.orelse], depth)
        if isinstance(a, ast.BoolOp):
            return self._all(fn, a.values, depth)
        if isinstance(a, ast.Subscript):
            return self._values(fn, a.value, depth + 1)
        if isinstance(a, ast.Call) and _called(a) in self.numbers:
            x = _arg(a, self.numbers[_called(a)])
            return None if x is None else self._values(fn, x, depth + 1)
        if isinstance(a, ast.Call) and _called(a) == "getattr" and ast.unparse(a.args[1]) == "'code'":
            rest = self._all(fn, a.args[2:], depth)
            return None if rest is None else self.errors | rest
        if isinstance(a, ast.JoinedStr) and isinstance(a.values[0], ast.Constant):
            head = str(a.values[0].value)
            return {f"LATCH_{k.upper()}" for k in self.kinds} if head == "LATCH_" else {head + "*"}
        if isinstance(a, ast.Name):
            local = [v for n in ast.walk(fn) for to, v in [_assigned(n)] if to == a.id] if fn is not None else []
            if local:
                return self._all(fn, [v for v in local if v is not None], depth)
            return self.consts.get(a.id)
        if isinstance(a, ast.Attribute) and isinstance(a.value, ast.Name) and a.value.id != "self":
            return self.consts.get(a.attr)
        return None

    def _all(self, fn: ast.FunctionDef | None, parts: list[ast.expr], depth: int) -> set[str] | None:
        out: set[str] = set()
        for p in parts:
            got = self._values(fn, p, depth + 1)
            if got is None:
                return None
            out |= got
        return out


def _given(a: ast.expr, numbers: dict[str, int]) -> list[str]:
    """The names whose value is the code itself, not one that only chooses between two codes. A number may follow the
    code (`_T3`, `_2`: `quiet.listed` takes both off); anything else after it makes another code, and is not told."""
    if isinstance(a, ast.Name):
        return [a.id]
    if isinstance(a, ast.IfExp):
        return _given(a.body, numbers) + _given(a.orelse, numbers)
    if isinstance(a, ast.Call) and _called(a) in numbers and (x := _arg(a, numbers[_called(a)])) is not None:
        return _given(x, numbers)
    if isinstance(a, ast.JoinedStr) and isinstance(a.values[0], ast.FormattedValue) and len(a.values) == 3:
        mid = a.values[1]
        if isinstance(mid, ast.Constant) and mid.value in ("_T", "_"):
            return _given(a.values[0].value, numbers)
    return []


def _returned(fn: ast.FunctionDef) -> list[str]:
    """The parameter `fn` gives back as it is or with a number after it, when that is all it does."""
    params = [p.arg for p in fn.args.args if p.arg != "self"]
    given = [_given(n.value, {}) for n in ast.walk(fn) if isinstance(n, ast.Return) and n.value is not None]
    names = {x for g in given for x in g}
    return sorted(names) if given and all(given) and len(names) == 1 and names <= set(params) else []


def _calls(node: ast.AST, fn: ast.FunctionDef | None) -> Iterator[tuple[ast.FunctionDef | None, ast.Call]]:
    for n in ast.iter_child_nodes(node):
        if isinstance(n, ast.Call):
            yield fn, n
        yield from _calls(n, n if isinstance(n, ast.FunctionDef) else fn)


def _pairs(n: ast.Assign) -> list[tuple[ast.expr, ast.expr]]:
    to, v = n.targets[0], n.value
    if isinstance(to, ast.Tuple) and isinstance(v, ast.Tuple):
        return list(zip(to.elts, v.elts, strict=False))
    return [(to, v)]


def _called(c: ast.Call) -> str:
    return c.func.attr if isinstance(c.func, ast.Attribute) else c.func.id if isinstance(c.func, ast.Name) else ""


def _arg(c: ast.Call, at: int) -> ast.expr | None:
    if len(c.args) > at:
        return c.args[at]
    return next((k.value for k in c.keywords if k.arg == "code"), None)


def _assigned(n: ast.AST) -> tuple[str, ast.expr | None]:
    if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
        return n.targets[0].id, n.value
    if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
        return n.target.id, n.value
    return "", None


def undecided(p: Pages) -> list[str]:
    """What is on neither list, and every page whose code cannot be told: one line each, with its place."""
    out = [f"{c} ({', '.join(sorted(at))})" for c, at in p.codes.items() if c not in RINGS and c not in SILENT]
    out += [f"{f}*" for f in p.families if f not in SILENT_FAMILIES]
    out += [f"a code that cannot be worked out: {' '.join(x)}" for x in p.unknown if x not in PLACES]
    return sorted(out + [f"pages from a place that is not followed: {x}" for x in p.handed_on])


def test_qp_the_source_is_read_everywhere_but_in_mutmut_s_own_copy() -> None:
    """Skipped only where the tree really holds mutmut's functions: a checkout whose folder is called `mutants` is read,
    or this fails."""
    assert mutmut_s_copy(Path("/x/mutants/src/quantdesk_execution"))
    for other in (
        "/x/src/quantdesk_execution",
        "/x/mutants/repo/src/quantdesk_execution",
        "/x/mutants/quantdesk_execution",
    ):
        assert not mutmut_s_copy(Path(other))
    copies = any("__mutmut_" in p.read_text("utf-8") for p in SRC.rglob("*.py"))
    assert reads_the_source.args == (copies,)


@reads_the_source
def test_qp_every_page_code_is_on_the_ringing_list_or_is_written_down_as_silent() -> None:
    assert undecided(Pages(SRC)) == [], "decide each: quiet.RINGS, or quiet.SILENT with one word why"


COMING: set[str] = set()  # raised by a branch not merged yet: none since all are joined


@reads_the_source
def test_qp_a_code_is_no_longer_coming_once_its_source_is_here() -> None:
    p = Pages(SRC)
    here = p.codes.keys() | {f"LATCH_{k.upper()}" for k in p.kinds}
    assert not COMING & here, (
        "take it out of COMING: its branch is merged, and the lists are checked for it from now on"
    )


@reads_the_source
@pytest.mark.parametrize("code", sorted(RINGS - COMING))
def test_qp_every_ringing_code_is_one_this_tree_raises(code: str) -> None:
    """A code renamed where it is raised, and not on the list, would ring as one nobody decided."""
    assert code in Pages(SRC).codes


def test_qp_no_code_is_on_both_lists_and_every_silent_one_says_why_in_a_word() -> None:
    assert not RINGS & SILENT.keys() and not [c for c in RINGS if c.startswith(tuple(SILENT_FAMILIES))]
    assert all(w.isalpha() for w in [*SILENT.values(), *SILENT_FAMILIES.values()])


def test_qp_only_what_is_on_the_silent_list_is_silent() -> None:
    assert not [c for c in SILENT if listed(c)] and not [f for f in SILENT_FAMILIES if listed(f"{f}X")]
    assert all(listed(c) for c in RINGS)


@reads_the_source
def test_qp_the_silent_list_and_the_places_hold_nothing_that_is_gone() -> None:
    p = Pages(SRC)
    latches = {f"LATCH_{k.upper()}" for k in p.kinds}  # decided for each, paged or not
    assert (
        SILENT.keys() - p.codes.keys() - latches - COMING == set()
        and SILENT_FAMILIES.keys() == p.families
        and PLACES.keys() == p.unknown
    )


@reads_the_source
@pytest.mark.parametrize(
    ("body", "told"),
    [
        ('def f(gw):\n    gw._page_once("BRAND_NEW")', "BRAND_NEW (x.py:"),
        ('def f(self, t):\n    self._tpage(t, "BRAND_NEW")', "BRAND_NEW (x.py:"),
        ('def f(self, t):\n    self.oms.note_once(t, "BRAND_NEW", note_every=True)', "BRAND_NEW (x.py:"),
        ('def f(gw):\n    gw.page("LEASE_LOST" if gw.a else "BRAND_NEW")', "BRAND_NEW (x.py:"),
        ('NEW: Final = "BRAND_NEW"\ndef f(gw):\n    gw.page(NEW)', "BRAND_NEW (x.py:"),
        ('NEW = "BRAND_NEW"\ndef f(gw):\n    gw.page(x.NEW)', "BRAND_NEW (x.py:"),
        ('def f(gw):\n    code = "BRAND_NEW"\n    gw.page(code)', "BRAND_NEW (x.py:"),
        ('def tell(gw, what):\n    gw.page(what)\ndef f(gw):\n    tell(gw, "BRAND_NEW")', "BRAND_NEW (x.py:"),
        ('class E(Exception):\n    code = "BRAND_NEW"', "BRAND_NEW (gateway.py:"),
        ('STANDING = ("brand_new",)\ndef f(gw, kind):\n    gw.page(f"LATCH_{kind.upper()}")', "LATCH_BRAND_NEW ("),
        ('def f(rep):\n    rep.codes.append("BRAND_NEW")', "BRAND_NEW (x.py:"),
        ('def f(gw, k):\n    gw.page(f"BRAND_{k}")', "BRAND_*"),
        ("def f(gw, d):\n    for c in d:\n        gw.page(c)", "a code that cannot be worked out: x.py f"),
        ("def f(gw):\n    Watch(gw, tell=gw.page)", "not followed: x.py gw.page"),
        ("def f(page):\n    Watch(page)", "not followed: x.py page"),
        (
            'class W:\n    def __init__(self, page):\n        self._alarm = page\n    def f(self):\n        self._alarm("BRAND_NEW")',
            "BRAND_NEW (x.py:",
        ),
        (
            'def nth(code, n):\n    return code if n < 2 else f"{code}_{n}"\ndef f(gw, n):\n    gw.page(nth("BRAND_NEW", n))',
            "BRAND_NEW (x.py:",
        ),
        ('def say(gw, code, k):\n    gw.page(f"{code}_{k}_MORE")', "a code that cannot be worked out: x.py say"),
        ("def f(gw):\n    tell = gw._page_once", "not followed: x.py gw._page_once"),
        ('def f(pager):\n    pager.fire("k", "t", "m", 5)', "not followed: x.py pager.fire"),
        ("def f(gw, d):\n    gw.page(d.pop())", "a code that cannot be worked out: x.py f"),
    ],
)
def test_qp_a_new_code_is_found_however_it_is_raised(tmp_path: Path, body: str, told: str) -> None:
    """The real tree and one more module, as a branch would bring it."""
    for p in SRC.rglob("*.py"):
        to = tmp_path / p.relative_to(SRC)
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_text(p.read_text("utf-8"), "utf-8")
    (tmp_path / "x.py").write_text(body + "\n", "utf-8")
    before = {x.split(" (")[0] for x in undecided(Pages(SRC))}  # told by the test above, once
    found = [x for x in undecided(Pages(tmp_path)) if x.split(" (")[0] not in before]
    assert len(found) == 1 and told in found[0], found
