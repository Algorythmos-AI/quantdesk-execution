# Ported from trading-lab-research@96b66c09 tests/unit/test_broker_isolation.py; changes: the live adapter, the one send path (oms/sender), the cancel-only handle, no paper broker names.
"""Only the adapter talks HTTP to the broker, only the sender places orders, and a rollback gets a handle that cannot
place anything."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from quantdesk_execution.broker.cancel_only import CancelOnlyClient

ROOT = Path(__file__).resolve().parents[2]
PKG = "src/quantdesk_execution"
ADAPTER_OK = {f"{PKG}/broker/alpaca.py", f"{PKG}/runtime.py", f"{PKG}/broker/stream.py"}
PLACE_OK = {f"{PKG}/oms/sender.py"}
ORDER_PATHS = ("/v2/orders", "/v2/positions")


def violations(rel: str, tree: ast.AST) -> list[str]:
    out = []
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            names = [mod] + [f"{mod}.{a.name}" for a in node.names]
        elif isinstance(node, ast.Call):
            fn = node.func
            called = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
            if called in ("import_module", "__import__") and node.args and isinstance(node.args[0], ast.Constant):
                names = [str(node.args[0].value)]
            if called == "place" and rel not in PLACE_OK and rel != f"{PKG}/broker/alpaca.py":
                out.append(f"{rel}: calls place()")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if any(node.value.startswith(p) for p in ORDER_PATHS) and rel != f"{PKG}/broker/alpaca.py":
                out.append(f"{rel}: names a trading route")
        elif isinstance(node, ast.Attribute) and node.attr == "_CancelOnlyClient__b":
            out.append(f"{rel}: reaches inside CancelOnlyClient")
        for n in names:
            if n.startswith("quantdesk_execution.broker.alpaca") and rel not in ADAPTER_OK | {
                f"{PKG}/broker/stream.py"
            }:
                out.append(f"{rel}: imports the live adapter ({n})")
            if n.startswith("alpaca") or n.startswith("requests"):
                out.append(f"{rel}: imports a broker SDK or a second HTTP stack ({n})")
    return out


def test_no_order_capable_handle_outside_the_adapter_and_the_sender() -> None:
    found = []
    for f in sorted((ROOT / "src").rglob("*.py")):
        rel = f.relative_to(ROOT).as_posix()
        found += violations(rel, ast.parse(f.read_text(), rel))
    assert found == []


@pytest.mark.parametrize(
    "src",
    [
        "from quantdesk_execution.broker.alpaca import AlpacaBroker",
        "import quantdesk_execution.broker.alpaca",
        "import importlib; importlib.import_module('quantdesk_execution.broker.alpaca')",
        "__import__('quantdesk_execution.broker.alpaca')",
        "from alpaca.trading.client import TradingClient",
        "broker.place(req)",
        "c.post('/v2/orders', json={})",
        "client._CancelOnlyClient__b.place(o)",
    ],
)
def test_the_scan_catches_each_way_around_it(src: str) -> None:
    assert violations(f"{PKG}/kill/sneaky.py", ast.parse(src))


def test_the_cancel_only_handle_exposes_look_and_cancel_only() -> None:
    assert {n for n in dir(CancelOnlyClient) if not n.startswith("_")} == {
        "account",
        "positions",
        "open_orders",
        "cancel",
    }

    class Full:
        def cancel(self, oid: str) -> None:
            self.c = oid

    c = CancelOnlyClient(Full())  # type: ignore[arg-type]
    with pytest.raises(AttributeError):
        c.extra = 1  # type: ignore[attr-defined]
