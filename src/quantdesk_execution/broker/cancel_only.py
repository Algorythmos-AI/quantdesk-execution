# Ported from trading-lab-research@96b66c09 src/wt/brokers/cancel_only.py; changes: wraps the live adapter; account check before any rollback (#665); no paper keys.
"""A broker handle that can only look and cancel.

A rollback (`qd-rollback execution`) must cancel this gateway's working orders before older code takes over, and
nothing more. It gets a `CancelOnlyClient`: account, positions, open orders and cancel. There is no place, so a bug in
the rollback path cannot open or enlarge exposure. The wrapped broker sits in a name-mangled slot and is never
returned. The account is read and checked against the owner's policy before anything is cancelled (#665).
"""

from __future__ import annotations

from collections.abc import Callable

from quantdesk_core.safety import AccountPolicy

from quantdesk_execution.broker.base import Broker
from quantdesk_execution.types import Account, BrokerOrder, Position


class AccountCheckError(RuntimeError):
    pass


class CancelOnlyClient:
    __slots__ = ("__b",)

    def __init__(self, broker: Broker) -> None:
        self.__b = broker

    def account(self) -> Account:
        return self.__b.account()

    def positions(self) -> list[Position]:
        return self.__b.positions()

    def open_orders(self) -> list[BrokerOrder]:
        return self.__b.open_orders()

    def cancel(self, broker_order_id: str, *, protective: bool = True) -> None:
        self.__b.cancel(broker_order_id, protective=protective)


def connect(factory: Callable[[], Broker], policy: AccountPolicy, account_ref: str) -> CancelOnlyClient:
    """The live broker, wrapped, after its account has been checked against the owner's policy (#665)."""
    c = CancelOnlyClient(factory())
    v = policy.violations(account_ref, c.account().account_number)
    if v:
        raise AccountCheckError(",".join(v))
    return c
