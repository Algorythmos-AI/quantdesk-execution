"""Measurement only: what the smallest cures of the lost store with a slow cancel would do. DB_CURE=1: the closers' early sell also runs while the
store is lost, up to the cut-off, and `_ask_stop` leaves the stop's id to it."""
import os

from quantdesk_execution.broker import statuses
from quantdesk_execution.oms.manager import OMS
from quantdesk_execution.risk.database_lost import DatabaseLost

if os.environ.get("DB_CURE") == "1":
    was_ended, was_ask = OMS.awaited_stop_ended, DatabaseLost._ask_stop

    def awaited(self, t):
        o = self.s.outage
        if not o.lost():
            return was_ended(self, t)
        if o.late(self.sell_calls(t)):
            return False
        o.lost = lambda: False
        try:
            return was_ended(self, t)
        finally:
            del o.lost

    def ask(self, t):
        if t.stop_broker_id and t.exit_hold_stop == t.stop_broker_id and self.gw._own_close_due(t) and not self.late():
            self._tries[t.trade_id] = len(t.protect_cids)
            return
        was_ask(self, t)

    OMS.awaited_stop_ended, DatabaseLost._ask_stop = awaited, ask
