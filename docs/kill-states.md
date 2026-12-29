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
never holds the gateway's lock for more than 5 s across broker calls (the rest carries on at the next poll; one exception,
in step 4):
1. a working entry is cancelled and confirmed (a fill meanwhile is honoured);
2. one fresh position read: when the account holds fewer shares than the trade's own lots the stop stays, nothing is
   sold and `EXIT_POSITION_SHORTFALL` is paged;
3. the calls of the close are **held** in the protective budget first (each stop's own read, its cancel and the read that
   confirms it, for two stops twice; then the fresh read, the sell,
   and the stop rested again; three more for a partial), all or none; only then is the stop cancelled and the
   cancel **confirmed** (unconfirmed: the next polls go on with the calls still held; they stay held
   until the stop rests again or the trade is closed; a cancel asked once that the broker still has not shown
   three minutes on is read once more and, when the stop still rests, taken as lost: the stop is the trade's stop
   again and the held calls go back). A stop is never cancelled unless the calls to
   sell or to rest it again are already held, and a partial sends its sell only while it holds what puts every lot
   back under one stop;
4. a second fresh read sizes the sell to `qty_available` and never more than the trade's own lots; an option sell (this one, the stop, every exit) goes out `position_intent` `sell_to_close`, so one beyond what is held is never sent as a short opening (R37). When all the lots are held and the broker calls none
   of them free yet, though the stop's own answer says it has ended, the position is read again every 0.5 s before the stop goes back: for 3 s, and for
   8 s at the second and third try. Those two may go past the 5 s, one trade a poll. Nothing free at the second try pages
   `EXIT_LOTS_NOT_FREE`, once a trade (state-machine.md, LF-1);
5. a collared marketable limit sell: bid less 0.5 %, then 1 %, then 2 %, one per poll; between attempts the stop is
   rested again, so the position is never bare;
6. a market order only as the last resort, only while the symbol's halt state is positively `trading` (halted or
   unknown: never), and never in the opening minute;
7. three broker refusals of a trade's sell (not counted: one because a stop of the trade whose end is not known still
   holds the lots, state-machine.md, LO-16) stop its sells (`SELL_REFUSED_REPEATEDLY`, paged once): the stop is rested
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
   on (F2);
10. whatever kept it from filling, a trade still held five minutes after this flatten, the session end, the expiry
   flatten or the close for a silent engine began is paged, once for each such close and each process (`FLATTEN_NOT_FLAT`, [quiet-hours.md](quiet-hours.md)): a page only, the flatten goes on as before.

**Other sources of state 1:**
- an unreadable kill file or folder (core: state 1 with `unreadable`, paged; never escalated to 2 or 3);
- an engine heartbeat older than 30 s (`POST /v1/heartbeat`): that engine's working entries are cancelled;
- a market-wide circuit breaker (market-data's `market_wide.halted`, or an unreadable answer): every engine (H6).

**Close-only mode (E11).** When the lease store cannot be read, a gateway whose own lease has not run out keeps
reducing risk: entries stop, but stops, exits, flattens and cancels still go out. Entries stop too when the store can be
read but the last good renewal began 45 s ago or longer (`LEASE_NOT_HELD`), whatever its row says, also inside one very slow poll. Its own lease counts as run out
10 s before its recorded expiry (a safety margin against clock drift and a slow renewal), so a standby can never act
while this one still might. From the cut-off of a lost store on (DB-3, below) no new sell goes out and no trade's stop is
cancelled. Only another writer (a different holder or a higher fencing token) stops everything. The
holder id is the host name, the process id and a random suffix, new for every process; there is no override.

**The wait for the lease store has a limit kept on this side (DB-0, `lease/bounded.py`).** The statement timeout is
the database server's own, so a server that is frozen (its process stopped, its kernel still answering) never enforces
it, and a call on a connection already open waited for as long as the server did, with the gateway lock held: no kill,
no session end, no stop, no page. TCP keepalive and user timeouts do not see such a server either. So the store's calls
are made by one thread of its own, and a poll, or an intent, waits for it 2 s at most, all its calls together
(`LIMIT_S`). After one failure the store is not asked again in that poll or intent, and the rest goes on as with a store
that cannot be reached (close-only, above).

A store that is only slow is not lost by this. A renewal that takes longer than the poll waits goes on by itself, and the
next poll has its answer; the lease's window then runs from the START of that call, and an answer older than its own
window renews nothing. A row read that comes late is dropped: no check passes on an old one. One call is ended 10 s after
it began (`LINK_S`), at the first poll or intent after that: its socket is shut down and its connection dropped. There is
one thread, one call at a time and at most one connection, however long the store is away. On a good connection a renewal
is one statement: the advisory lock is asked for once a connection, and held for as long as it lives. Measured against a
real Postgres 16, one run each:

| Store | After one dropped session |
|---|---|
| round trip 0.2 s | renewed at the third poll |
| round trip 0.5 s | renewed at the fourth poll |
| name lookup 2.2 s | renewed at the third poll |
| 1.5 s for every statement | first renewed at the fourth poll, then at every poll; nothing latched, no order sent. Entries are refused (`LEASE_NOT_HELD`), from about 1 s a statement on (simulated, not on the real Postgres): an entry reads the row twice, in 2 s |

From nothing, a server 0.8 s and 1.0 s away was first renewed at the fourth and the fifth poll. At 1.5 s it never was,
in nine polls: most likely the connect alone outlasts its own 5 s. That is a store that cannot be reached.

**Our own old session is not another writer (DB-1).** A call given up, or a link that died, can leave this gateway's old
session alive in the server, still holding the advisory lock. When the lock is not granted but the row still names this
holder, under its own token and unexpired, the renewal has failed like one that could not be reached: the lease last
granted runs on by this gateway's own clock, and not a second longer. Any other row is refused at once, as ever. Every
connection asks the server to end it about 11 s after its link dies (server-side keepalive and TCP user timeout).
Measured on a Postgres 16 in a container, single runs: after a pause of 8 s and of 40 s the old session was gone within
half a second and the next poll renewed; after a dead link, without those settings, the old session kept the lock for
another 5 s (link dead for 10 s), 22 s (60 s) and more than 75 s (150 s); with them, in six runs of six, it was gone 10
to 12 s after the link died and the first poll after the link's return renewed.

**After a freeze the next gateway can wait one more TTL.** A renewal that lay in the frozen server's socket is carried out
when the server runs again, and the row is then this holder's for 120 s from that moment. A gateway that still polls simply
goes on. If it is gone, the next one gets the lease only when the row runs out: 120 to 121 s after its return, in three runs.
There is never a second writer: an answer to a call given up is not used, and the next gateway is refused until then. A
gateway that is refused lets the advisory lock go at once, so an old and a new one can overlap at a deploy.

**A lease store lost for 45 s closes the trades, or leaves them under their stops (DB-2 to DB-6,
`risk/database_lost.py`).** With the store out of reach this gateway may send for 110 s after the START of its last good
renewal, and then nothing.
A trade still open by then has only its stop at the broker. So:

- **From 45 s**, with three polls in a row whose renewal could not reach the store, every open trade is closed by the
  existing flatten, reason `DATABASE_LOST` (DB-2, DB-6). A renewal that is refused is another writer, not an outage:
  nothing is sent. A good renewal ends it, and a trade whose stop was not touched yet stays open.
- **A delivery is not closed** (`docs/reconcile.md`, section 4): it is a trade of no engine, nothing sells it but the owner,
  and it keeps its plain stop, which is read back and paged like any other. It counts as a held trade in the cut-off. The
  owner's request to sell one waits, in order, while no sell may go, and is tried once the lease is renewed. A request that
  is tried and held back counts as acted on, whatever held it back: nothing is sold, there is no page, and it is not tried
  again. The delivery keeps its stop, or gets a new one once the old one's cancel is confirmed. The owner looks and asks
  again.
- **Each trade is closed, held for, paged and carried out by itself**: an error in one keeps no other from its turn, nor the
  latch, the end of the arming and the pages behind it. It is paged `DATABASE_LOST_CHECK_FAILED`, and that trade is tried
  again at the next poll; until then it keeps what rests for it.
- **Only with a price in hand** (DB-4): the quote is fresh, trading and has a bid above zero. Without one the stop is
  left alone (`EXIT_NO_QUOTE`, journalled) and the next poll asks again.
- **After the cut-off** (DB-3) no trade's stop is cancelled and no new sell goes out, whoever asks: this rule, kill 3, the
  session's end, the expiry, an engine. A working sell is taken back, the stop is rested again and read back. A stop the
  broker refuses then is tried again at every poll until the window ends, and uses up none of the trade's tries. The
  cut-off counts from three missed renewals, or from 45 s after the last good one, whichever is first: one missed renewal
  beside one slow broker call holds nothing back. Not from the third miss alone: with broker calls of 5 to 7 s it can come
  too late, and in 7 to 10 of 19 simulated cases no stop rested when the window ended; counted this way, in none of 1188.
- **The calls of the way back are held before a stop goes** (`WAY_BACK_CALLS`, `broker/budget.py`): while the lease does
  not renew, whoever closes a trade holds five calls more than on an ordinary day: for the sell's cancel, the read that
  shows it landed and the read of the stop put back, and for the two reads round the stop's own cancel, for until that
  cancel is confirmed no sell may go and no stop may rest. With every window of the minute used up by other traffic a
  trade had neither for up to 56 s without those two, measured, and has neither for 8 s at most with them. Without room
  for all of them the stop stays and the trade waits for the next poll
  (`EXIT_DEFERRED_BUDGET`). A trade whose sell began before the outage holds them from the first poll that has them free.
  A sell's cancel that this gateway's own budget refused in an outage is not waited for: one read, and the next trade. Trades without any stop go
  first, parts next, trades given up last. Held at most, measured: 9 calls for one trade and 12 for a part; 27 for four
  trades and 36 for four parts, of the 120 of a minute. Two closes and the polls' own reads can use up a minute: a third
  trade may then wait under its stop until the lease renews.
- **A stop whose cancel is out is read by its id, at the start of every poll of the outage** and before anything else is
  spent on its trade: never judged from the last complete view, which is as old as the last poll in which the account, the
  orders and the positions could all be read. Until the read shows how the stop ended, nothing is sent for its lots. Then
  what it had filled is booked first, and the rest is sized from the trade's own lots: a stop that filled closes the trade,
  also while the positions cannot be read. A trade that a poll would leave with neither a stop nor a sell gets its stop at
  the end of that poll, before the cut-off as well. What the answer to a sell of that poll said it filled is booked first
  (DB-7), so that stop is for the lots that are left, and none goes out when none are.
  With the store well too, that answer is booked as soon as it comes: a second rule that closes the trade in the same poll
  finds only the lots that are left, and with none left it asks for nothing and pages nothing. Before that a second rule
  could ask for more than the trade held when another trade had the same contract: in 10 of 120 measured cases, 2 of them
  with the store well; now in none.
  A free call is used when there is one, one read a poll. With every window used up it is a call the trade holds, and then
  the reads come 2, 4, 8 and 16 s apart, 16 s from there on. After its stop's cancel a trade holds 7 calls or more and the
  reads leave one, for the new stop: at least 6 reads, over 46 s, where the way back from 70 to 110 s is 40 s long. A trade whose cancel
  was out before the outage holds 4: 3 reads in 6 s, and from there on it is read with a free call only. When only one call
  is left the new stop goes out and is not read back: `DATABASE_LOST_NO_STOP` is then paged although it rests.
  The sell's own cancel is followed the same way. A sell goes out only while the trade holds as many further reads as its
  stop's cancel took; without them the stop goes back instead.
- **The reads by id wait by themselves after a failure** (`broker/alpaca.py`): a failing order list does not hold them up. All
  of them share one wait, so a dark broker costs a poll one time-out more at the most, and not one for each trade: with the
  orders endpoint hanging to its 10 s, the longest poll was 22.4 s (12.4 s with one wait for both), and 24.6 s with the
  store lost (14.6 s).
- **The store back between a stop's cancel and its landing**: this rule's close ends there, and the stop goes back in the next
  poll that sees the cancel landed, not after the 15 s for which an ordinary exit keeps it away for its sell. From the
  first renewal that is granted, each trade this rule was closing is followed for one window more (110 s): its cancelled stop
  is read by its id at the start of every poll, and one rests at the end if that stop has ended and nothing was sent. So a
  view that fails just then hides nothing. While a stop rests the follow-up does nothing. A sell that already works, whoever
  sent it, is followed through a view that stays away: it fills, or is taken back after its ordinary time and the stop rests
  again. It starts no exit, but for the ordinary one after a stop that the broker refused more than three times
  (`PROTECT_FAILED_CLOSING`): that one starts without a view too, and reads the position itself before it sells.
- **The page of that time**: a trade with neither a stop nor a sell for 60 s is paged `DATABASE_LOST_NO_STOP`. An order that
  this gateway asked away and cannot read counts as gone, so the page can come for a stop that rests, when the broker lost
  the cancel. The 60 s run on through a second outage, unless a stop rested or a sell worked in it.
- **What the follow-up does not cover**: it ends after 110 s, so a trade that becomes bare in its last 60 s is not paged by
  it. A store that first refuses the lease and grants it later leaves nothing to follow, like a restart. It follows the
  trade and not one stop, so it also ends the 15 s for which a new exit keeps the stop away: with a broker whose cancels
  land later than an exit waits, that exit may not sell before the follow-up ends, and the stop rests meanwhile. Lots that
  were sold by hand while no view came are still held in our books, and a stop is sent for them: for an option the broker
  is expected to refuse it (not tried at the broker), for a stock with no position left it could open a short.
- **The store back while a sell still works**: those calls stay the sell's own (`DatabaseLost.way_back`), whoever sent it,
  until it has filled, was taken back or is known absent; for one window (110 s) at the most, since a sell's end may never
  be known, and not at all once the lease is refused. The sell has its ordinary time again, then the ordinary way back.
  Without this, a store back 45 to 60 s after the last good renewal left the sell's cancel unconfirmed for as long as
  other traffic used every window up. Which sells these are is known in memory only (below).
- **Past 45 s a renewal is asked for once more before a stop is cancelled or a sell sent.** Renewals are asked at the start of a poll, and a slow broker can make
  one last a minute. With the last good one 45 s old or older, one more is asked before a stop is cancelled or a sell
  sent: granted, the exit goes on; failed, the outage's clock decides; refused, nothing goes.
- **A trade whose protection was given up before the outage** gets its stop back from the cut-off on, since no sell may go
  any more: tried once a poll, never beside a sell that works or whose cancel is not confirmed, and only while two calls
  can be held for it. Once the lease renews, its close goes on as before, one sell a minute, and takes that stop away first
  like any exit, also after a restart. Between those sells it has no stop, as before the outage.
- **A partial exit** leaves a stop for the rest only until it is over, so it is held back unless all of its way back fits
  before the cut-off: 16 calls and 18 s, counted from the first missed renewal. Then the full stop is not touched.
- **Limit, a part with every window used up.** It must be closed or accepted before any trade of more than one contract.
  Two contracts, one of them sold in an outage by an engine's exit, and from that sell on other traffic takes every free
  call for over a minute. If the sell does not fill and its cancel takes 1 s or more to land, the contract that comes back
  gets no stop before the window ends: one of two is without for 40 to 69 s, to the end. So it was in 15 of 24 simulated
  scenes (the part asked for 20, 30, 40 or 50 s after the last good renewal, the cancel landing after 0 to 12 s); whole
  were those with a cancel that landed at once or a part asked for at 50 s. The page `DATABASE_LOST_NO_STOP`: with the
  store lost all the time it came in every such scene, at 74 to 78 s where the sell's cancel had not landed by then, else at
  about 115 s. **With the store back at 90 s and the windows still full it did not come** in the nine scenes whose cancel
  took 1 to 5 s: the contract stayed without a stop to the end of the scene, over 160 s, and the stop of the other one
  counted as the trade's. The other contract keeps its stop, nothing is sent beside an order that can still sell,
  and nothing is sold twice. The cause: the stop of the rest was sent after the last whole view, so a
  stop for both needs four calls (that stop's read, its cancel, the read of that, the new stop), and the trade holds three.
- **Limit, one contract with every window used up after the return of the store**: 67 s with neither a stop nor a sell were
  seen in one simulated night.
- **An entry that still works is cancelled** from 45 s on, even after one missed renewal, at every poll while one more call
  ends inside the window, the cut-off or not: a fill after the window would have no stop. It can only end a purchase. What
  it had filled gets its stop at once.
- **An exit held back by the cut-off** is journalled `EXIT_DEFERRED_DATABASE_LOST` and remembered. Once the lease is
  renewed it is carried out once, also after a restart, whether or not its engine posts it again. So is one that
  followed this rule's own sell, once that sell was taken back.
- **The gateway stays off** (DB-5): the standing latch `database_lost`, written on this host without the database, disarms
  it and refuses every arming until the owner removes the file. It trips too when nothing is held but the gateway is
  armed. A latch that a full disk kept from being written refuses arming from memory, and is written as soon as it can
  be; a restart before that loses it. An outage shorter than the start does not latch. A process
  started while the store is away counts from its own start: it sells nothing, since it holds no lease, and it latches.

*The cut-off is a latest time, not a promise.* It is the earlier of 70 s and

    110 s  -  20 s to spare  -  5 s between calls  -  5 broker calls x every held trade x the slowest call

A second stop of a trade (left by the lost sell of a part) adds three calls, here and wherever else an exit's way back is
counted (`OMS.second_stop_calls`). The five calls: ask for the sell's cancel, read it cancelled, read the position, rest the stop, read it back. The 5 s: a
renewal that fails (2 s), the wait between two polls (2 s), a cancel's landing (1 s). The slowest call is the slowest of the
last five, as many as an exit makes up to its sell; with none measured, 10 s. So one slow reply is forgotten once five quick
ones have followed. That is safe for one trade: a cancel or a sell sent just before 70 s and the two calls after it, each
of the longest a call can take (3.05 s to connect, 10 s to read), end at 109.2 s, and the stop is still sent inside the
window. With more trades, beside a second stop, or for the sale of a part 70 s do not leave that time: there the slowest
call of the last two minutes counts. The cut-off can so move back later within one outage. A stop read back before
that counts as kept (`DATABASE_LOST_STOP_KEPT`) only while no cancel of it is out; taken after all, it is put back, or its
absence paged, anew. And an exit starts only if the five calls up to its sell still fit
before the cut-off, a stop's cancel only if the three calls up to its sell do. For one trade:

| Slowest broker call | Cut-off | What happens (simulated clock, sell never fills) |
|---|---|---|
| 0.2 s | 70 s | stop cancelled at 50 s, back at 72 s: 38 s left |
| 2 s | 70 s | stop cancelled at 54 s, back at 76 s: 34 s left |
| 5 s | 60 s | five calls from 45 s end at 70 s: the stop is never touched |
| 10 s | 35 s | before the start: the stop is never touched |

A fixed 70 s alone would not do: with 10 s calls the stop would be read back at 70 + 50 = 120 s, after the window. Against a
real Postgres (broker calls of 0.15 s, cancels landing in 0.5 s) the stop was back at 70.9 to 75.3 s, 34.7 to 39.1 s before
the end, in two runs each with the server paused, stopped and its network link cut.

| Page | Meaning |
|---|---|
| `LATCH_DATABASE_LOST` | the outage reached the start: the gateway began to close its trades, and stays off. What became of each trade is below the table |
| `DATABASE_LOST_SOLD` | the trade was sold by this rule |
| `DATABASE_LOST_NO_TRADE` | no trade was open when the outage reached the start |
| `DATABASE_LOST_NOT_LATCHED` | the latch file could not be written: arming is refused from memory only. **Do not restart the gateway before it is written** |
| `DATABASE_LOST_STOP_KEPT` | the trade was not sold; its stop was read back at the broker, and is its only protection until the lease is back |
| `DATABASE_LOST_NO_STOP` | the trade was not sold and no stop was read back. **Look at the broker now** |
| `DATABASE_LOST_CHECK_FAILED` | the rule itself, or its step for one trade, failed in a poll; it is tried again at the next, and the other trades went on |

How each trade ended, in the morning:

- `DATABASE_LOST_SOLD`: this rule sold it.
- `DATABASE_LOST_STOP_KEPT`: the sell had to end first (the cut-off). The trade is open under its stop.
- Neither, and no page of the two below: the database came back before a sell filled, and the trade is open under its
  stop; or it ended another way (its stop, the engine's own exit, the session's end); or it is a delivery, which this
  rule does not sell. An open trade ends as on any day: by its stop, the engine's exit or the session's end.
- `DATABASE_LOST_NO_STOP` and `DATABASE_LOST_CHECK_FAILED` ring, also in the quiet hours. Only these two ask for a look
  at the broker at once.

A trade that this rule began to close and did not sell, paged `DATABASE_LOST_STOP_KEPT` or not at all, is `open` again and
this rule's reason is taken off it once the lease is renewed, the broker has shown the end of every sell of it (its own
answer for that order, not only the order list; after a restart the order list is enough), what its sells and its stops
sold no longer counts as held, and a stop with no cancel out rests for all the trade holds. A price that is still missing
does not hold it back: the lots are sold, and the price is booked when it comes. Not while a kill, a silent engine, the
session's end or the expiry closes it. When this happens after the sell's end was read, the trade's file notes
`REOPENED_AFTER_DATABASE_LOST`.

Once each in an outage. From the second outage of a process on, the codes carry its number (`LATCH_DATABASE_LOST_2`,
`DATABASE_LOST_SOLD_2_T1`), since core sends one page a key in half an hour.

A trade that is held back pages these and not `FLATTEN_FAILED`: the cut-off is a deferral, nothing failed.

*What this does not cover.*
- The gateway restarts while the store is away: it holds no lease and sends nothing. The stops at the broker stay, but a
  trade whose stop was just cancelled stays without one as long as the store stays away, and up to about two minutes more:
  the new process waits until 120 s after the last renewal that reached the row. The two minutes hold only while the
  minute's windows have calls left; with other traffic in them the longest seen was 258.5 s. This is the price of the rule:
  in the simulated nights with a restart in the outage, more were without a stop and a sell for over 60 s than with no rule
  at all (94 and 61 against 32 and 22, in two sets), since without it no stop is cancelled in an outage.
- **After a freeze the next gateway can wait one more TTL** (above): about 120 s from the store's return, when the old
  gateway is gone. There are never two holders, and the stops rest meanwhile.
- **A gateway that hangs after a freeze, its connection alive, keeps the next one out for as long as it lives,** also when
  the row has run out: its session holds the lock. Nobody manages a trade then, but there is no second writer, and the
  stops rest. The next gateway pages `LEASE_LOST` when it holds a trade, and its `/health` names `LEASE_NOT_HELD`, for
  longer than the two minutes above. End the old gateway's process; the next poll of the new one then gets the lease.
- **A restart just as the store comes back, with a sell of this rule still working,** forgets the calls held for undoing it.
  The next gateway takes the sell back like any other. With every window used up by other traffic its cancel can be
  refused: in 7 to 11 of 120 simulated nights with sells that do not fill, the sell then went on working, with no stop,
  for as long as that traffic lasted. It was never without both for more than 4.2 s.
- **Two stops on one trade, every window used up from the cancel on, and the store back 48 to 52 s after the last good
  renewal:** in the simulation part of the lots had neither a stop nor a sell for up to 21.8 s, and every lot was under a
  stop again by 73 s. With the store away throughout it was up to 10 s, and 76 s.
- **Another trade's exit while a sell of the outage still works** (the store back, for one window at the most) holds the
  way back as well. With 10 to 12 free calls left in the minute it waits under its stop, up to 73 s in the simulation,
  where on an ordinary day it would go. It never cancels its stop without the calls that follow.
- **A renewal that takes longer than 2 s loses its poll.** With 1.5 s a statement one renewal 0.6 s slower than the rest
  was missed, and the next poll held the lease again. It takes three in a row and 45 s to start the close.
- **A store 1.5 s away for each round trip** was never renewed on a new connection (above): it is treated as a store
  that cannot be reached.
- **A broker so slow that fewer than three polls fit in the outage.** The start needs 45 s and three missed renewals. When
  one poll or one exit lasts most of the outage, the store can be back before the third miss, after 60 to 90 s in the
  cases seen (calls of 2 to 3 s): then nothing is latched and the gateway stays armed. The cut-off holds from 45 s all
  the same.
- **The engine's own exit, its sell taken back as the store returns,** can leave the trade `exiting` under its resting stop:
  only a trade with this rule's reason is set `open` again. Seen in 5 of 48 simulated scenes, all with a frozen store that
  was back 68 to 72 s after the last good renewal. The stop cannot be raised (`NOT_OPEN`) until a new exit has sent its
  sell and that was taken back, and `unprotected` does not count the trade: a stop that is lost is still put back, and
  `NO_KNOWN_STOP` is still paged. A new exit, kill 3, the session's end and the expiry sell it as any other trade; a fill
  of its stop closes it under the reason of the exit that did not happen.
- **This rule's own sell whose send was lost and that is settled as never arrived** (`absent`: the broker does not know it,
  which is not an end it has shown) can leave the trade `exiting` for good, when it is settled anywhere but where the poll
  follows that sell. Its stop rests, but it cannot be raised (`NOT_OPEN`) and `unprotected` does not count the trade. The
  same for a sell whose end only the order list has told, for as long as the broker does not answer for it. A new exit, a
  kill, the session's end and the expiry still close it. Not seen in 20 simulated scenes with a lost send: each ended `open`.
- **Two contracts, one sold by this rule and the trade then open again:** no page says that one was sold. The trade's file
  has the fill (`SELL_FILL_BOOKED`).
- `DATABASE_LOST_NO_STOP` can be paged now and then for a stop that does rest, when it could not be read back.
- A do-not-exercise instruction is still sent after the window has ended, as before this rule.
- A latch folder that cannot be written, and then a restart: the latch is lost with the memory that held it.
- **The latch file removed in the last seconds before the store is back** stays removed, and so does one removed while the
  store answers and refuses to renew, for as long as it does: it is put back only by a poll that could not reach the store. The gateway is disarmed all the same, and takes a new arming then.
- **A store that can be read but does not renew, past 110 s** (an old session still holds the lock). While its row names this
  gateway, also a row that has run out, a stop can still be put back, and a purchase or a sell of ours cancelled: when the row was read nobody
  else had taken it. A gateway that takes it between that read and the send is not seen. No trade's stop is cancelled and no
  sell goes out then: the cut-off holds.
- **A trade the broker refuses every stop for**, given up before the outage or not, has none: nothing can be sold after the
  cut-off. Paged `DATABASE_LOST_NO_STOP`.
- The host or its network is down, or the broker cannot be reached.
- **The reads by id fail**, also when they are the only ones: the order list shows that a cancelled stop is gone, not whether
  it filled. None is put beside it, and its lots have neither until such a read answers. Paged `DATABASE_LOST_NO_STOP`.
- **A sell whose cancel lands more than about 10 s late, with every window used up to the end:** its lots have neither until a
  window has a call again. Paged the same.
- **Lots sold by hand at the broker after the stop's cancel**: the trade's own books still have them, so the way back sends
  a stop for them at every poll until the window ends, and the broker refuses it.
- **A sell whose cancel is not confirmed, or whose send had no clear answer, has no stop put beside it**: both could fill,
  and that sells the lots twice. An unknown sell is settled only after 120 s, past the window. Paged
  `DATABASE_LOST_NO_STOP`.
- **A broker that turns slow after the stop's cancel or the sell.** The 20 s to spare hold for calls that stay as slow as
  they were measured, not here. Simulated from 0.2 s a call, turning slow at any time from 44 to 75 s, one trade: at 5 s
  a call the stop was accepted at 96 s at the latest, at 7 s at 106 s; at 10 s, turning slow from 66 to 71 s, it was not
  back in time, and paged. Two trades: at 6 s a call a stop sent inside the window arrived at 112 s; at 10 s, turning
  slow at 54 s, one trade had no stop, and paged. A call begun inside the window can arrive one call's time after it: the
  lease's 10 s margin is for that.
- A stop left smaller than the lots after a part fill, or by a part whose sell was taken back only after the cut-off, is not
  resized then.
- The start needs three failed polls, so polls that a slow broker makes long start it later than 45 s.

**Entries off, not a disarm.** Three failed market-data entitlement reads over at least 90 s (`ENTITLEMENT_LOST`), a
lost priority-5 page (`PAGE_LOST`) or no pager at all (`PAGER_UNAVAILABLE`) stop entries only. They are not kill states
and not disarms: exits, stops and flattens carry on, and entries resume by themselves once the cause clears.
`ENTITLEMENT_LOST` clears at the next good read.

**`PAGE_LOST` holds for the New York day (W2, plan-safety 2026-12-18).** core's `Pager.check()` (read at every poll and
before every entry) hands a lost priority-5 page over once. The gateway writes it to `/data/page-lost.json` (code, New
York date of the loss, UTC time; temp file, fsync, rename) and keeps entries off until the New York date changes, across
restarts: a clean check later that day proves nothing was delivered, so it clears nothing. From the next New York day the loss no
longer counts, but the file stays: only a new loss writes over it, and no process removes it. So a clock that stepped a
day ahead and was then put right reads the file again and holds again, and a clock set back holds a loss dated after
today. A file that cannot be read or holds no valid date keeps entries off (logged once,
`page_lost_file_unreadable`), across the day change, until it is removed. Only the owner removes it, on the host,
with the gateway disarmed, and only after a test page has reached the phone: `sudo rm
/srv/quantdesk/execution/page-lost.json` (the file the gateway sees as `/data/page-lost.json`). No agent, script or job
removes it. A scheduled job never writes
or removes the file.

**A passing pager check taken after the loss ends it too (A9, core 0.3.0).** `PAGE_LOST` also ends when
`/data/pager-check.json` holds a passing check (today's, both channels `accepted`, the same rule as the arming
refusal below) whose time is strictly later than the loss's `lost_at`: both channels took a request after the page
was lost, which is what `PAGE_LOST` doubts. It holds instead when the loss has no readable time (no `lost_at`, or
one with no offset), when it is held in memory only (the file could not be written, or a job), for a check taken at
or before the loss, and for one stamped ahead of the gateway's clock (by any amount: the arming rule's 5 s slack is
not given here). The check runs in the job container, so it proves the job's client and the secret files as they are
now; the gateway read them at its start. **After rotating a pager secret, restart the gateway before running the
check to end a loss:** a gateway still holding the old token could otherwise have a loss ended by a check that its
own pager would not pass. The file is left as it is, so a later run of the check
that fails the same day brings the loss back. The owner's way to end a loss early is to run the check by hand
(`sudo systemctl start qd-execution-pager-check.service`) once the pager is known to work. core (0.3.0, and 0.3.1
still) gives the gateway no signal that a later priority-5 page was delivered (`Pager.fire` returns nothing; its outcomes are
private), so a delivered page does not end it. `PAGE_LOST` is not paged (the pager is what failed); it shows in `entries_off_codes` and as the `pager` check of
the health document (status `degraded`).

**No pager, no entries (W3).** When the gateway's pager cannot be built (its secret files missing or malformed) it logs
`pager_unavailable` and refuses every entry with `PAGER_UNAVAILABLE` for the life of the process; positions it already
holds are managed as before. It is not written to disk: a restart with a working pager starts with entries on (unless
`PAGE_LOST` is held).

**No arming on a calendar not fetched today (`CALENDAR_STALE`).** P-CAL 4 fetches the calendar again on the first
poll of each New York day; a failed fetch keeps the held one, which goes on answering for the dates it covers
(`CALENDAR_REFETCH_FAILED` is paged). A new arming, and the restore of an accepted one after a restart, are refused
`CALENDAR_STALE` while the held calendar was not fetched on today's New York day or none was ever fetched (a
restarted gateway holds none until a fetch succeeds); a failed or unreadable read is never fresh. The 09:20
arm-window check fetches its own calendar, so it reads serve's age from serve's health (`calendar_fresh`, code
`CALENDAR_STALE`); a document without that check is reported as failing. That health check reads `degraded` while it
holds, so the desk is never shown all clear on a kept calendar. Nothing else reads it: a session already armed is
not re-judged or disarmed, entries, exits, stops and flattens go on with the kept calendar exactly as P-CAL 4 says,
and the fit-to-manage ping has no word for it
(`test_calstale_a_failed_refetch_after_arming_never_disarms_or_holds_entries_exits_or_the_fit_ping`). With a calendar
held, the daily fetch comes after the poll's protective work and after the arming is read, so a record refused for
it is accepted on the poll after a fetch succeeds. In particular, an arming record that first lands on the first poll
after New York midnight is refused `CALENDAR_STALE` once (an `ARM_REFUSED` page) and goes through on the next poll,
1 to 5 s later, when that day's fetch succeeded; an arming accepted before midnight is never re-judged. A health
document taken between midnight and that poll's fetch (a few seconds) reads `calendar_fresh` degraded; one taken after
a failed fetch reads degraded until a fetch succeeds. What the owner does about a `CALENDAR_STALE` at 09:20:
`docs/runbooks/arming-refusals.md`.

**No arming without this morning's pager check (`PAGER_UNVERIFIED`, A9, decision 3).** The `pager-check` job (09:05
New York, Monday to Friday, `jobs.pager_check`) sends one quiet test per channel through core's `Alerts.probe()`:
Telegram silent, Pushover `users/validate.json` then a priority -1 message. It never pages at priority 4 or 5
(decision 4). It writes `/data/pager-check.json` (temp file, fsync, rename): `schema`
(`quantdesk-execution/pager-check@1`), `ny_date`, `ts` (when the check started, UTC with an offset) and `channels`, one
verdict for each of `pushover` and `telegram` (`accepted`, `refused`, `unreachable`, `not_configured`). An arming and
the 09:20 arm-window check refuse `PAGER_UNVERIFIED` unless that file reads, parses, has this schema, is dated today
(New York) with a time on that date not ahead of the clock (5 s slack), and names exactly those two channels, each
`accepted`. Anything else refuses: no file, an unreadable or malformed one, another day (past or future), one
channel only, `not_configured` (so a Pushover left absent, decision 6, means no arming is ever possible), `refused`,
`unreachable`. At arming it is also refused when the serving gateway's own pager was built without one of the two
channels (R1: a bad Pushover pair turns only Pushover off in core, so Telegram still pages). An arming refused before
09:05 is checked again at every poll and goes through once the check passes. `PAGER_UNVERIFIED` refuses an arming
only: it is not in `entries_off`, it is not a fit word (every night before 09:05 has no check for the new day, and a
held position must not fail the dead-man ping for it), and no exit, stop or flatten reads it. An arming already
accepted is not re-judged by a later check.

The job exits 0 when both channels accepted, 3 when the check ran and a channel did not (its unit's dead-man ping,
`qd-execution-pager-check`, then says `/fail`), and 1 when the verdict could not be written. The earlier verdict is
removed (unlink, folder fsync) before anything is probed, so a run that fails, cannot write or is killed at its 120 s
timeout leaves no file and arming refuses `PAGER_UNVERIFIED`; if that removal fails the job probes nothing, replaces the file (temp file and rename) with a failing verdict if it
can, and exits 1. Where the folder refuses the rename too, an earlier pass from the same New York day stays readable to
arming: the job's exit 1 (the unit failing, its dead-man ping) is then the only sign, and the owner should not arm on
that day's check.
A run whose `Alerts` cannot be built (a bad Telegram pair) or whose probe raises
still writes a failing verdict. It shares `/data/alerts` with the gateway but builds no gateway, no broker, no lease
and no Pager, and calls nothing but `probe()`: it reads the Pushover refusal hold there (a held channel is `refused`)
and writes only the Pushover `.last` time (a spooled Pushover retry then waits its 5 s gap after the probe). It never
flushes, claims or writes the spool, the latches or the 60 s markers.

**A scheduled job's pages (A9).** core's Pager sweeps its root's priority-5 markers and claims each overdue
one. The other jobs (`arm-window-check`, `expiry-sweep`, `eod-reconcile`, `deliveries-read`, `account-fields`) page
from their own root, `/data/alerts-jobs`, so none can take the gateway's lost page away from it, and each closes its
pager before it exits (at most 15 s) so its pages are not left in a queue, then flushes its spool once more. A page
that did not go out (a priority-5 page lost, or any page still in the job's spool, which nothing flushes until the next
job runs) turns its clean exit into 1, and the unit's own alert pages the owner from the host.

**Roles (core v0.3.1).** Every `Alerts` names the role of its process (`owner`): the serving gateway `exec-gateway`
on `/data/alerts`, every job `exec-jobs` on `/data/alerts-jobs`, and the 09:05 pager check `exec-jobs` on
`/data/alerts` (it only probes and claims nothing; the role means that nothing built there without a Pager of its own
could claim the gateway's marker ahead of it). A priority-5 page's 60 s marker records the role and the instance that
raised it. That instance claims it at 60 s: the gateway's own lost page still turns entries off (`PAGE_LOST`) 60 s
after it was raised. Any other instance claims it only at 120 s, leaving a tombstone from which the raising instance,
if it still runs, raises it too. **The cost, accepted:** a restarted gateway is a new instance, so a lost page its
predecessor raised turns entries off at 120 s, not 60 s, and never later
(`test_a_restarted_gateway_raises_its_predecessor_s_lost_page_at_120_s`). **Until then it takes no entry
(`PREDECESSOR_PAGE_UNCLAIMED`).** The lease can free before that claim, so from its start the gateway holds entries
while any priority-5 marker on `/data/alerts` was raised by another instance (a predecessor, a 0.3.0 one with no
owner) or cannot be read. When the last such marker is gone, the hold ends only after one of the pager's watchdog
sweeps that started after that has finished and the pager has been checked once more: a marker this gateway claimed
has raised `PAGE_LOST` by then (held for the day, W2), so no entry slips between the two, and one that went because
the page was sent ends it with nothing lost. A hold that lasts 300 s (past every claim; markers that cannot be read)
is paged URGENT as `PREDECESSOR_PAGE_UNCLAIMED`, so entries are never off in silence.
It is not `PAGE_LOST` itself, which is written to disk and held by the owner's rules even after the page is
delivered. Entries only: exits, stops, flattens and the fit-to-manage ping never read it
(`test_a_restarted_gateway_takes_no_entry_until_it_has_claimed_and_raised_its_predecessor_s_page`,
`test_the_predecessor_hold_never_holds_an_exit_a_stop_or_a_flatten`). Two pins keep the lease from opening the
window too: its TTL is at least the 120 s claim delay, and nothing releases or shortens it, serve's stop included
(`test_the_lease_outlives_a_predecessor_s_claim_delay`, `test_serve_never_releases_the_lease_on_stop`). With its role, a job's `Pager.close` also counts its own
priority-5 pages still spooled and unsent as lost. The exit is the same 1 the spool count already gave, counted once
(`test_a_job_s_lost_page_at_exit_exits_1_counted_once`), with one case stricter than 0.3.0: a page the job's last
retry flush then sends was already counted at the close, so the job still exits 1
(`test_a_job_page_spooled_at_close_counts_lost_even_if_the_last_flush_sends_it`).
Lost data entitlement was listed as a disarm in plan section 4; since re-review E8 it is entries-off, by design: the
entitlement probe can fail for reasons that pass (a market-data restart), and a disarm would end the session for the
day. The named test is `test_e8_three_failed_entitlement_reads_turn_entries_off_and_a_good_read_turns_them_on`.

**What a kill never does:** block an exit, a stop or a flatten (#712); clear itself (only the owner clears, with a
reason code, through the api); adopt or sell a position the gateway did not open (C5).

**The gateway going silent:** the off-host healthchecks.io check pages within 2 minutes; the broker-side stops are
the backstop; the manual fallback is the Alpaca app runbook (quantdesk-infra).

**Fit to manage positions (B1, `jobs.fit_ping`, once a minute).** The check `qd-execution` reports more than being
alive. Each tick the gateway works out, from memory and the latch files only (no broker call, no lease-store read),
whether it is fit:

- Watching is armed, or holding: a trade of ours holds a position, the last broker view has a position of any size
  (one the OMS does not know, a delivered one), or reconcile has confirmed a position finding (`UNKNOWN_POSITION`,
  `POSITION_SHORTFALL`, `SHORT_POSITION`). This is decided first, from memory, before any calendar or close-time code.
- Not watching (disarmed and flat, e.g. a weekend): a success ping while the journal is healthy, else nothing, as
  before. A quiet weekend never pages, even if the fit itself cannot be worked out.
- Watching: fit when every condition below holds. The first that fails, in this fixed order, is the reason word:
  `JOURNAL_FAILURE` (journal healthy), `LEASE_NOT_HELD` (the lease as last renewed), `BROKER_VIEW_STALE` (account
  view at most 30 s old, `SNAPSHOT_MAX_AGE_S`, not the 10 s entry limit), `RECONCILE_MISMATCH` (a confirmed position
  finding: placed right after the view because it is only known from a fresh view, and before everything else because
  a position nobody accounts for matters at every hour), `BROKER_CLOCK_STALE` (a good broker clock read at most 90 s
  ago, `_clock_fresh` as entries use it: an answer too late to prove the skew is inside the bound is not one, FF-4; the limit of that is under
  "A clock difference late answers hide" below), `CALENDAR_NOT_COVERED`, `TRADE_STREAM_DOWN` (up, or down
  for under 300 s, `STREAM_DOWN_PAGE_S`; a down time that reads as ahead of the clock is not fit),
  `UNPROTECTED_LATCH` (the latch, or its file unreadable), `POSITION_UNPROTECTED` (every held position
  `protected_at_broker`, or inside its 2-poll unprotected latch: counted fewer than 2 fresh polls with no stop working,
  or left out by the latch while it is not open, its stop send was rate-limited, a flatten runs, an exit order works,
  or its stop is held back for an exit until `exit_hold_until`), `ENTITLEMENT_LOST`, `PAGE_LOST` (in `entries_off`; on
  this branch only the entry gate sets it, so the word goes out once an entry was refused for it; with
  fix/page-lost-latch, #39, it is held and set at every poll), `PAGER_UNAVAILABLE` (no pager check wired, as
  `runtime.build` leaves it when the pager cannot be built, or the code in `entries_off`, #39). A fit that cannot be
  worked out is `FIT_UNREADABLE`.
- Outside the regular session (proven: today's close has passed, at the close itself included, or a calendar whose
  days can be trusted gives no session today or one not open yet; a day that cannot be told gets the full rule):
  armed or holding needs only the journal, the lease, the broker view and reconcile. Entries are refused outside the
  session (`MARKET_CLOSED`), and a day stop lapses at the close, so a weekend arming never pages. A gateway does not
  stay armed while a trade of its own holds a position after the close: at the first poll with a fresh broker view
  that finds one (after today's close, or a trade of an earlier day), the standing latch `held_past_close` trips
  (`risk/standing.py`): `LATCH_HELD_PAST_CLOSE` is paged once at priority 5, the session is disarmed with the reason
  `LATCH`, and no arming is taken, the next day's included, until the owner removes the latch file. With nothing
  armed the latch trips all the same and no disarm is written. The gateway goes on watching the position (holding),
  under this off-hours rule. A position still held after today's close is also paged once a New York day as
  `OVERNIGHT_HOLD` at priority 4 (kept in memory: a restart the same day pages it again), and never fails the check.
- Fit and not failing: a success ping. Failing starts once 2 of the last 3 ticks were unfit (one unfit tick alone sends
  nothing; a gateway that flaps fails), and sends `/fail` every tick with the tick's word, or the last word on a fit
  tick, until 2 fit ticks in a row: then a success ping resolves the check. The body is the word only (core's client
  sends it as `host execution <WORD>`). A gateway lock busy for over 5 s sends nothing that tick. A fault in the ping is
  logged once per exception class (`fit_ping_failed`, the class name only) and never stops the publish.
- The ping only reports. It never disarms, flattens, cancels, or changes a latch or `entries_off`.

**The standing stops (`risk/standing.py`).** Five conditions each trip a standing latch of their own, exactly as
`unprotected` does (`risk/latches.py`): a file under the data folder's `latches/`, with no date, in force across days
until the owner removes it. Each pages `LATCH_<KIND>` once at priority 5, and an armed gateway is disarmed with the
existing reason `LATCH`; while the file stands every arming is refused (`LATCHED`) and every entry is refused with
`LATCH_<KIND>`. Exits, flattens and stops are never refused for a latch.

| Latch | Trips when | What else the gateway does |
|---|---|---|
| `engine_silent` | an engine that holds a trade has sent no heartbeat for 10 minutes, in session. Timed on the heartbeats' own clock, from its last heartbeat, or from the gateway's start when it has sent none since, never on the wall clock | flattens that engine's trades: collared limit sells, one a poll, never a market order on an option. Another engine's trades and the gateway's own deliveries are not touched |
| `exit_not_flat` | an engine's exit or flatten of a whole trade was first asked 5 minutes ago and, in session, the trade still holds. A later ask does not start the time again; an exit meant to leave lots starts nothing (before the entry's fill is booked it is measured against what the entry was sent for; a flatten always starts it) | nothing new is sent: the stop stays, a flatten's own tries go on |
| `sell_refused` | the broker refused a trade's sell 3 times with none taken in between, an engine's exits or the gateway's own flatten. A sell the gateway's own call budget turned away was never asked of the broker: it neither counts nor ends the count (it still counts toward the block, `SELL_REFUSED_REPEATEDLY`) | as before: the stop is put back after every refusal, a flatten tries one collared sell each 30 s in session |
| `held_past_close` | a trade still holds a position after its session's close, once the poll's own closes have run, or is of an earlier day (found at a later start). Also when nothing is armed: then no disarm is written, and the file refuses the next arming | nothing new is sent; the session-end flatten and `OVERNIGHT_HOLD` are unchanged |
| `blind_exits` | an engine posts the first blind exit (`EXIT_BLIND`, or `EXIT_BLIND_R<n>` for a later attempt: all of one trade's are one) of a second trade on one New York day. Counted from what is on disk, so a restart loses nothing; an exit the gateway cannot match to a trade is not counted. The day's count is kept when the file is removed: the old count alone trips nothing, that engine's next blind exit of the day trips it at once | the exit itself goes out as any other |

The first-fill closers (F7) add no latch. A trade the gateway closes because it could not keep it protected (more than
3 tries to rest its stop again, the H1 timer) trips `unprotected`: the gateway does not stay armed after such a close.
A fill with no stop the broker has shown within 60 seconds, on the broker's own times (the entry's `filled_at`, the
stop's `submitted_at`, never the times of the polls that saw them), is treated the same way: noted
`STOP_NOT_CONFIRMED_IN_TIME`, closed by the same closer (`PROTECT_FAILED_CLOSING`, collared limit sells, one try a
minute until flat) and `unprotected` trips. A stop the broker once gave an id and no longer knows (a 404) proves nothing:
a trade with a stop of its own resting now is not closed for it. A stock's stop that is the broker's own leg of the entry is live with the
fill and is in time. The closer goes on with a trade left `exiting` after its sell ended, and adds nothing while a sell
of the trade still works.

The mark is taken back (noted `STOP_WAS_IN_TIME`) when a first stop whose send was lost is found after all and the broker
proves it: the stop rests for every lot held, the broker's own two times say that it was there within the 60 seconds,
its cancel is not asked and no sell of the trade is without a proven end. With a time that is missing, unreadable or
before the fill the mark stays, and the trade is closed; so it does while the order list is unread after a restart. The
latch and the disarm stand in either case. *Known limit:* a trade whose close had already sent a sell can stay `exiting` under
its stop then. It is protected and can be closed, but no raise of its stop is accepted (`NOT_OPEN`).

**The closers' time.** Closing a late trade, or a silent engine's, starts by cancelling its stop. That is asked only
when what is left of the poll's 5 s holds the cancel, its landing and the sell, at the times the broker has just taken;
otherwise the stop rests on and the trade is worked before any other at the next poll, the oldest try first. A trade
that has waited its turn is gone on with whatever is left. Once a cancel is out the closer goes on with the trade at
every poll, until a sell is out or the stop rests again. With a read of 1.8 s and a cancel that lands after 2.5 s no poll
holds the whole of it: the lots of one, two and four such trades were without a working order for up to 13, 18 and 27 s
at a time in the tests; at ordinary speeds under 6 s.

**The sell before a new stop** (kill 3, the session's end, the expiry rule, a late trade, a silent engine). A stop that a
close has asked away is held back for 15 s, once per stop and never longer. A change, for the owner to accept: a
close that is still due tries its sell once a poll before a new stop is rested, within the 15 s and after them. Until now the new stop came
first and the close cancelled it again: with a broker that lands a cancel between two polls this went on for ever, and
nothing was sold. The try is made only when the stop is known to have ended, by its own order's answer or by the views
that an ordinary close accepts; a 404 or a row missing from the list says nothing. What the try cannot sell is under a
stop again in the same poll once the 15 s are over; within them it can be without a stop for up to 15 s, as before. That
stop stays for the poll; a sell whose answer was lost counts as working, and no
stop goes beside it. An exit that nobody asks for again gets its stop back after the 15 s, as before. While the lease
store is lost only its own rule decides. A second change, for the owner to accept too: a trade just filled that never had
a stop gets it before another trade's early sell, so that its first stop comes no later than it did. `EXIT_STOP_UNCONFIRMED` and `FLATTEN_NOT_FLAT` page as before.

From the cancel's landing to the sell it takes one trade at most the 2 s between two polls and 8 broker calls, when the
broker answers for the stop, and 12 with an entry beside it that has not filled. When the stop's own lookup says 404 or
fails it took 24 s and 19 s in one test at 1 s a read (19 s and 15 s before). An entry beside it that has just filled costs the
closing trade 1, 3 and 5 s more at 1, 3 and 5 s a read. A read that is refused at that moment costs one more round, under a stop. Measured
with kill 3 and one trade, at 1, 2, 3, 5 and 9 s a call and cancels that land after 0.3 to 40 s: 21 of 30 cases closed
before and are unchanged, 9 never closed and now do.

*Known limit:* in those 9 the longest single stretch without a working order is longer than it was, for a sell needs two
position reads that a new stop does not. All of them together are shorter:

| A call | The cancel lands after | Longest stretch before | now | Together before (560 s, never sold) | now (sold) |
|---|---|---|---|---|---|
| 1 s | 12 s | 6 s | 7 s | 153 s | 7 s |
| 1 s | 20 s | 7 s | 9 s | 128 s | 9 s |
| 1 s | 40 s | 6 s | 7 s | 60 s | 7 s |
| 2 s | 40 s | 10 s | 14 s | 90 s | 14 s |
| 3 s | 8 s | 15 s | 21 s | 255 s | 21 s |
| 5 s | 8 s | 29 s | 39 s | 292 s | 39 s |
| 5 s | 12 s | 25 s | 35 s | 250 s | 35 s |
| 9 s | 12 s | 53 s | 71 s | 268 s | 71 s |
| 9 s | 20 s | 45 s | 63 s | 225 s | 63 s |

*Known limits, for the owner to accept, all at 9 s a call:* the longest stretch without a working order is 71 s for one trade, 81 s for a
silent engine and 107 s at the session's end or the expiry rule, the last two with an unfilled entry beside the trade.

*Known limit of the rule for first stops, with two trades that both close:* a trade just filled and never stopped gets
its stop first even when it is due to close itself. That costs one more broker call, which both sells wait for. Seconds
from its fill, seen 14 s later, under kill 3:

| A call | Its first stop, with the rule | without | Its own sell, with | without | The other trade's sell, with | without |
|---|---|---|---|---|---|---|
| 1 s | 21 s | 26 s | 50 s | 49 s | 25 s | 24 s |
| 2 s | 26 s | 36 s | 64 s | 62 s | 34 s | 32 s |
| 3 s | 31 s | 46 s | 87 s | 84 s | 43 s | 40 s |
| 5 s | 41 s | 66 s | 133 s | 111 s | 61 s | 56 s |
| 9 s | 61 s | 106 s | 196 s | 187 s | 97 s | 88 s |

At 5 s its time without a working order is 30 s and not 10 s; at the other speeds it is the same. This limit holds only
while one trade at a time is a condition of the first nights: with one trade the rule changes nothing. The rule must
skip a trade that is due to close itself before anybody raises the number of trades above one. Nor does it reach a trade
whose stop the broker ended by itself, for that stop's id is still the trade's.

*Known limit of several trades under kill 3,* a cancel that lands after 12 s, the longest stretch without a working order,
before and now: 2 trades at 3 s a call 30 s and 33 s; 4 trades at 1 s 15 s and 17 s, at 3 s 60 s and 69 s, at 5 s 72 s with
none closed in 560 s, and 125 s with all closed.

*Known limit of two trades that close together:* the trade whose stop has ended sells at the start of the poll, before the
other trade's working sell is followed. In one simulated night that trade then had neither stop nor sell for 22.8 s and not
5.4 s, after its sell was cancelled: our own call budget refused the reads that would have shown the cancel's end. The other
had neither for 0.2 s and not 7.1 s. The budget does not run out sooner than before. But the first trade's second close no
longer holds four calls, and what was given back of them had paid for the read of the second trade. With one trade there is
no other trade's working sell to go before, so this change of order does not arise.

*Known limit of an engine's own ask:* an exit or flatten that an engine posts once, or every 30 s, does not sell with 5 s a
call and a cancel that lands after 8 or 12 s: its stop is back before the next ask. Kill 3 and the session's end do close
there.

*Known limit, the lease store back while the stop's cancel is out:* when the database rule had begun to close the trade and
the cancel lands after the 15 s hold, the rule has taken the stop off the trade, so the sell before a new stop does not know
it. A new stop is rested first and the kill cancels it again, until the rule's follow-up of 110 s is over: the close comes up
to about two minutes late. Kill 3 at 50 s, a cancel that lands after 20 s, the store back at 62 s: sold at 185 s, after 5 new
stops. Nothing is sold twice. (Measured on the kill rule before it was joined with the rest, not again since.)

*The same with a close that comes due only once the store is back,* the rule having asked for the stop's cancel before. One
contract, kill 3 or the session's end due 0, 30 or 100 s after the return, seconds from then until it is sold:

| The stop's cancel lands after | Due at 0 s | at 30 s | at 100 s | The version before (06194b5) |
|---|---|---|---|---|
| 10 s | 34 s | 15 s | 15 s | 15 s |
| 20 s | 56 s | 92 s, after 3 new stops | 26 s | 47 s |
| 30 s | 73 s | 35 s | 35 s | 35 s |
| 60 s | 135 s | 64 s | 65 s | 65 s |

Sold once in every case, and never more than 2 s without a stop or a sell. The figures differ by up to 1 s between kill 3 and
the session's end.

*Known limit, the lease store lost and a slow broker.* The sell before a new stop does not run while the store is lost.
Measured with one contract, 0.2 s a call, the store away for good. Nobody pressing anything, the database rule alone:

| The stop's cancel lands after | What becomes of the trade |
|---|---|
| up to 11 s | sold, 51 to 63 s after the loss |
| 12 s and more | not sold, the stop rests again; `CANNOT_CLOSE` is paged after about 5 minutes |
| 56 s and more | not sold, and from the cancel's landing no stop until the store is back, then one within 3 s |

With kill 3 or the session's end due during the outage:

| Due | Sold when the cancel lands within | Slower |
|---|---|---|
| 10 s after the loss | 15 s | nothing is sold until the store is back, then 21 to 65 s later |
| 60 s after the loss | 11 s | nothing is sold until the store is back, then 19 to 65 s later |

Its stop rests meanwhile, but not always: with a cancel of 45 s (due at 10 s) and one of 60 s (due at 60 s) the trade had
neither a stop nor a sell until the store was back, 13 minutes in the measurement. Due at 10 s, a cancel of 60 s left it a
stop; due at 60 s, one of 45 s did. Between 30 and 45 s and between 45 and 60 s this was not measured. The version before
(06194b5) sells there with cancels of up to 60 s (due at 10 s) and 45 s (due at 60 s), partly after 70 s, when a sell could no
longer be taken back in time; due at 60 s with a cancel of 60 s it does not sell either, and has no stop.

One slow broker reply, of up to 13 s, no longer keeps the rule from selling, unless it comes within a few calls of the start.
A broker that takes about 4 s or more for every call still does: nothing is sold, and the stop stays, for an option until
the close, since it is a day order.

*Known limit, a broker that falls silent.* Once the stop's cancel is out and the broker answers nothing more, neither a sell
nor a new stop is sent: the old one may still rest. If it answers again before the window ends, the stop goes back. If not,
the trade has none until the store is back, and `NO_KNOWN_STOP` is paged. With two trades, a broker that turns from quick to
13 s a call between the cancels and the cut-off can leave one of them so too, though it answers every call.

**A fill without its price.** What the broker tells as filled counts as sold at once, also when it gives no price yet: no
sell and no new stop goes out for that lot. Any other lot of the trade is closed or protected as usual. The price stays
open. While no trade holds a lot or has an entry that can still fill, it is asked for in two polls, then every 30 s, by the
order's id and in the order list, also for a trade that closed that day, and on later days for one that sold lots without a
price (FP-2). After a minute without it `FILL_PRICE_MISSING` is paged, once a trade and silent in the quiet hours. Until the
price is known no entry is taken that day (`RESULT_UNKNOWN`). The wait never ends in a sell or a stop for those lots. What a
missing price does decide is in [state-machine.md](state-machine.md) (FP-2).

**What closes a trade, and what does not**

| Path | Closes the trade? | Its sell before a new stop |
|---|---|---|
| kill 3, the session's end, the expiry rule | yes, tried at every poll | yes, as above; not while the lease store is lost, and not always once it is back (the limits above) |
| a first stop that comes too late | yes, tried once a minute, and at every poll while the cancel of its stop is out | yes, as above |
| a silent engine | yes, tried at every poll | yes, as above |
| an engine's exit or flatten | yes, when the engine posts it again | no: with no new ask the stop is rested after the 15 s |
| the database rule (`DATABASE_LOST`) | yes, up to its cut-off | no: its own rule, unchanged |
| a trade that cannot be protected (`PROTECT_FAILED`) | yes, once a minute | not needed: it gets no new stop between its tries |
| **the daily loss, the weekly loss, an engine's loss** | **no: it closes nothing, it only disarms**; the trade stays under its stop | - |
| `held_past_close` | no: it closes nothing, it only disarms | - |

**The latch comes first.** For a trade given up, a late first stop and a silent engine the latch is tripped before the
sell, and never holds it back; a give-up inside an engine's own flatten latches at once too. Which latch a trade was a
reason for, and whether it stood, is on the trade's own file (`latched`), for every standing stop and every trade that
met its condition: a start counts a fault that never latched, the trade closed or not, and never one the owner has
cleared. A
sell the broker takes and then ends as `rejected` counts toward `sell_refused` like a refusal; the block after three
refusals is unchanged. A latch that could not be written is owed: it is tried at every poll, and until it stands no
arming is taken and every entry is refused `LATCHED`. So is every entry between a third refusal and the next poll, and
every entry while the gateway's own books still hold a trade 5 minutes after its exit was asked, or past its session's
close, also when no poll can read the account: the latch itself and its disarm wait for a view that was read.

**After a start,** while an engine that holds an open trade has not sent this process one heartbeat, no arming is
restored or taken and every entry is refused, both `LATCHED`: a restart cannot buy a silent engine ten more minutes of
entries. The refused arming is not paged for the first 120 s. Exits, stops and closers run as ever.
Under the owner's arming the api goes on showing that arming after the restart, while the desk refuses it and says so by
`ARM_REFUSED`; under an automatic arming the restart itself switches it off (`feat/auto-arm-hooks`).

**Known limits, kept as built.**

- A trading halt of 5 minutes or more during an engine's exit ends the night: `exit_not_flat` counts the time in a halt.
- A first stop later than 60 s after the fill closes the trade and ends the night, also when two sends of the stop were
  lost or the gateway was restarted right after the fill.
- Delivered shares still held at a close trip `held_past_close`, at each close until they are gone. Nothing can be armed
  until then: a file removed earlier is back within about 20 s.
- A gateway that dies between writing a latch file and paging it does not page that latch by name at the next start: the
  file refuses the arming, and `ARM_REFUSED` is what is paged.
- When the wall clock is set back, the closer's next try can wait that much longer. The lots stay under
  a stop or a working sell meanwhile, and `CLOCK_SKEW` has disarmed.
- A latch that cannot be written is also on its trade's file, and both are tried at every poll. If neither the latch nor
  the trade file can be written (a full disk), a restart forgets it. After `LATCH_UNREADABLE`, check the disk before
  arming.
- A latch file whose folder sync fails after the write is taken as written at the next poll. A power cut can then lose
  the latch.
- The 10 minutes of silence start again at a restart.
- An exit posted before the fill is booked, for exactly the lots of an entry that then fills only in part, starts no 5
  minutes: it was for fewer lots than the entry was sent for.

**Change of release.** A trade file written by a release without `latched`, `exit_asked_at` and `broker_sell_refusals` reads as a
trade with none of them: an exit asked or a sell refused before the change of release is not counted. A release with
the standing stops goes in only with the account flat.

The standing stops are checked once a poll, after everything the poll does by itself to protect or close a position (the
kill states, the session-end and expiry flattens, the do-not-exercise sweep) and before the poll disarms on the latches
in force. A check that fails stops neither the poll nor the other checks, is logged (`standing_check_failed`) and is
asked again at the next poll:

- a latch file that cannot be written when a stop trips is paged `LATCH_UNREADABLE` and, while armed, disarms as an
  unreadable latch does;
- a close by the closer that fails is logged and paged the same way and tried again (one with a page of its own, a lost
  lease, is paged as that); the trade trips `unprotected`;
- any other failure is paged `STANDING_CHECK_FAILED` at priority 5, once while it lasts, and resolved after it has
  ended. A read the broker refused disarms nothing (that stop could not be judged at that poll). Any other failure means
  a stop that is not being checked, and disarms with the reason `LATCH`, marked a fault.

To clear a standing stop the owner removes its file by hand, once the cause is understood, and says so in the record. While
the condition still holds the file is back at the next poll, and no arming is taken before that (`LATCHED`): the trade
must be flat, or the engine beating again, first. `unprotected` holds for as long as a trade the gateway could not protect
is open.

## Two known limits of a disarm

**A disarm that nothing could record is lost by a restart.** A disarm is written to the journal and to
`disarms.json`, and a restart reads it from either (E18). When neither could be written (a full disk, `JOURNAL_FAILURE`
and `DISARM_FILE_UNWRITABLE` paged), a process that starts again within the same arming knows of no disarm: the arming
is restored while its source still serves it, and entries are taken again once the disk has room. The same holds for
the journal's own failure when `disarms.json` alone could not be written. A cause that is still there is found again
by the first polls (a clock difference, a position nobody knows, lots without a stop), and a loss latch by its own file
or by the day's equity. One that has gone is not. After these two pages: do not start the process again under the same
arming before the reason is known.

A `disarms.json` that is there and cannot be read (FV-2) is not such a case: what it held is not known, so the arming comes
back disarmed (`DISARMED_JOURNAL_FAILURE`, paged, in the journal and told to the api), and the file is written anew. No file
is the usual state and disarms nothing. One case stays: a fault found while a new arming was still being refused is kept in
that file alone until the arming is taken (`over`). When the process dies then and the file is damaged as well, the next one
does not know of that fault and takes the arming; a fault that is still there is found again by its first polls.

**A clock difference late answers hide.** The host clock is compared with the broker's by a read that takes time, and
only what the answer proves counts (FF-4). A host clock 3 s off, over the 2 s bound, behind answers that take 2 to 5 s
could as well be inside the bound: it does not disarm (`CLOCK_SKEW`). It is no good reading either, so entries stop
once the last good one is 90 s old (`BROKER_CLOCK_STALE`): the last entry was taken 82 to 86 s after the clock went
wrong. A difference the answer cannot explain (10 s behind the same answers) disarms at the first read, after 32 to
35 s. Accepted: the difference cannot be proven from such answers. Exits, flattens and stops do not depend on it.
