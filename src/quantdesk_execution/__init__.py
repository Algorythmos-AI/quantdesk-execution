"""QuantDesk execution: the order gateway and the only holder of the live trading key.

Engines post intents; this package checks them against the owner's arming and the dollar limits, journals them in an
fsynced outbox, sends them to the broker, keeps every position protected at the broker, and reconciles with the
broker's own records. There is no shadow mode, no simulator and no dry run: code that must talk to the broker talks to
the one account the owner's account policy names, on the hosts core holds. No setting, flag or default selects an
environment (D-032), and no code in the order path branches on one.
"""

__version__ = "0.1.0"
