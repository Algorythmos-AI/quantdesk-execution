# Kill states (C4)

The kill files are core's (`quantdesk_core.kill.KillFiles`), written by quantdesk-api's owner controls into the
control folder that execution mounts read-only: `/control/ROOT` covers every engine (#709), `/control/<engine>` one
engine. The effective state is the higher of the two. The gateway applies it every poll (`kill/controller.py`).

| State | Entries | Working entries | Working exits | Protective stops | Positions |
|---|---|---|---|---|---|
| none | allowed (if armed and every check passes) | kept | kept | kept | kept |
| 1 NO_ENTRIES | refused `KILL_1` | cancelled | kept | kept | kept |
| 2 CANCEL_ALL | refused `KILL_2` | cancelled | cancelled | **kept** (risk reduction is never cancelled away, #712) | kept |
| 3 FLATTEN | refused `KILL_3` | cancelled | replaced by the flatten | cancelled one at a time, confirmed, then sold | closed |

**Flatten (state 3)**, per trade (`OMS.flatten`):
1. a working entry is cancelled and confirmed (a fill meanwhile is honoured);
2. the stop is cancelled and the cancel **confirmed** (unconfirmed: the stop stays and the next poll retries);
3. a collared marketable limit sell for the trade's own lots: bid less 0.5 %, then 1 %, then 2 %; between attempts
   the stop is rested again, so the position is never bare;
4. a market order only as the last resort, never while the symbol is halted (`halt.state` other than `trading`,
   unknown included) and never in the opening minute;
5. nothing exits into a halt (H6): the flatten waits, the broker-side stop protects meanwhile, and on resumption the
   collared limits run.

**Other sources of state 1:**
- an unreadable kill file or folder (core: state 1 with `unreadable`, paged; never escalated to 2 or 3);
- an engine heartbeat older than 30 s (`POST /v1/heartbeat`): that engine's working entries are cancelled;
- a market-wide circuit breaker (market-data's `market_wide.halted`, or an unreadable answer): every engine (H6).

**What a kill never does:** block an exit, a stop or a flatten (#712); clear itself (only the owner clears, with a
reason code, through the api); adopt or sell a position the gateway did not open (C5).

**The gateway going silent:** the off-host healthchecks.io check pages within 2 minutes; the broker-side stops are
the backstop; the manual fallback is the Alpaca app runbook (quantdesk-infra).
