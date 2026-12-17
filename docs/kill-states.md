# Kill states (C4)

The kill files are core's (`quantdesk_core.kill.KillFiles`), written by quantdesk-api's owner controls into the
control folder that execution mounts read-write (core's kill-file lock lives there; the gateway itself never writes a kill): `/control/ROOT` covers every engine (#709), `/control/<engine>` one
engine. The effective state is the higher of the two. The gateway applies it every poll (`kill/controller.py`).

| State | Entries | Working entries | Working exits | Protective stops | Positions |
|---|---|---|---|---|---|
| none | allowed (if armed and every check passes) | kept | kept | kept | kept |
| 1 NO_ENTRIES | refused `KILL_1` | cancelled | kept | kept | kept |
| 2 CANCEL_ALL | refused `KILL_2` | cancelled | cancelled | **kept** (risk reduction is never cancelled away, #712) | kept |
| 3 FLATTEN | refused `KILL_3` | cancelled | replaced by the flatten | cancelled one at a time, confirmed, then sold | closed |

**Flatten (state 3)**, per trade (`OMS.flatten`), **one cancel and one collared sell per position per poll**; a poll
never holds the gateway's lock for more than 5 s across broker calls (the rest carries on at the next poll):
1. a working entry is cancelled and confirmed (a fill meanwhile is honoured);
2. one fresh position read: when the account holds fewer shares than the trade's own lots the stop stays, nothing is
   sold and `EXIT_POSITION_SHORTFALL` is paged;
3. the calls that follow the cancel are **held** in the protective budget first (the cancel, the fresh read, the sell,
   and the stop rested again; three more for a partial), all or none; only then is the stop cancelled and the
   cancel **confirmed** (unconfirmed: the next polls go on with the calls still held; they stay held
   until the stop rests again or the trade is closed; a cancel asked once that the broker still has not shown
   three minutes on is read once more and, when the stop still rests, taken as lost: the stop is the trade's stop
   again and the held calls go back). A stop is never cancelled unless the calls to
   sell or to rest it again are already held, and a partial sends its sell only while it holds what puts every lot
   back under one stop;
4. a second fresh read sizes the sell to `qty_available` and never more than the trade's own lots;
5. a collared marketable limit sell: bid less 0.5 %, then 1 %, then 2 %, one per poll; between attempts the stop is
   rested again, so the position is never bare;
6. a market order only as the last resort, only while the symbol's halt state is positively `trading` (halted or
   unknown: never), and never in the opening minute;
7. three broker refusals of a trade's sell stop its sells (`SELL_REFUSED_REPEATEDLY`, paged once): the stop is rested
   and the owner decides; a flatten (this one, the session end, the expiry flatten, a protection given up) still tries
   one collared limit sell every 30 s (`BLOCKED_SELL_EVERY`, from the last try, sent or not), only inside the session
   and before its close, never a market order, and a sell the broker takes ends the block (A1);
8. nothing exits into a halt (H6): while the symbol is **positively** halted the flatten waits (the broker-side stop
   protects meanwhile) and pages `FLATTEN_DEFERRED` at once; when the halt state is only unknown, or market-data is
   unreachable, it waits at most 5 minutes (or until the close minus 5 minutes) and then closes with collared limits
   on the broker's own mark (E6); with a quote whose halt state is `unknown`, the same bound, then the collared limits
   off the bid (`FLATTEN_HALT_UNKNOWN_EXPIRED` journalled, F1). The bound runs from the first unknown reading; a
   confirmed halt or a `trading` reading resets it, so time in a confirmed halt never counts. Past the three collars
   while still unknown, a stock gets the widest collar again each poll, never a market order
   (`FLATTEN_LADDER_EXHAUSTED`, paged once a trade);
9. an option is never sold at market: only collared limits, tried again on the next poll (E10). A bid of zero is no
   quote: nothing is sold off it (`FLATTEN_NO_BID`, journalled and paged once a trade; an exit or a delivery close
   without a limit is refused `EXIT_NO_BID`). A failure in one trade's flatten is journalled `FLATTEN_FAILED` and
   paged with the exception's own code when it has one (`LEASE_NOT_HELD`, ...), else `FLATTEN_FAILED`; the poll goes
   on (F2).

**Other sources of state 1:**
- an unreadable kill file or folder (core: state 1 with `unreadable`, paged; never escalated to 2 or 3);
- an engine heartbeat older than 30 s (`POST /v1/heartbeat`): that engine's working entries are cancelled;
- a market-wide circuit breaker (market-data's `market_wide.halted`, or an unreadable answer): every engine (H6).

**Close-only mode (E11).** When the lease store cannot be read, a gateway whose own lease has not run out keeps
reducing risk: entries stop, but stops, exits, flattens and cancels still go out. Its own lease counts as run out
10 s before its recorded expiry (a safety margin against clock drift and a slow renewal), so a standby can never act
while this one still might. Only another writer (a different holder or a higher fencing token) stops everything. The
holder id is the host name, the process id and a random suffix, new for every process; there is no override.

**Entries off, not a disarm.** Three failed market-data entitlement reads over at least 90 s (`ENTITLEMENT_LOST`), or a
pager that cannot deliver (`PAGE_LOST`, core's `Pager.check()` before every entry), stop entries only. They are not
kill states and not disarms: exits and stops carry on, and entries resume by themselves once the cause clears.
Lost data entitlement was listed as a disarm in plan section 4; since re-review E8 it is entries-off, by design: the
entitlement probe can fail for reasons that pass (a market-data restart), and a disarm would end the session for the
day. The named test is `test_e8_three_failed_entitlement_reads_turn_entries_off_and_a_good_read_turns_them_on`.

**What a kill never does:** block an exit, a stop or a flatten (#712); clear itself (only the owner clears, with a
reason code, through the api); adopt or sell a position the gateway did not open (C5).

**The gateway going silent:** the off-host healthchecks.io check pages within 2 minutes; the broker-side stops are
the backstop; the manual fallback is the Alpaca app runbook (quantdesk-infra).
