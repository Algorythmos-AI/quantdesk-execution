"""QuantDesk execution: the order gateway and the only holder of the live trading key.

Engines post intents; this package checks them against the owner's arming and the dollar limits, journals them in an
fsynced outbox, sends them to the broker, keeps every position protected at the broker, and reconciles with the
broker's own records. There is no shadow mode, no paper profile and no dry run: code that must talk to the broker
talks to the live broker (`quantdesk_core.config.Environment.LIVE`, the only environment there is).
"""

__version__ = "0.1.0"
