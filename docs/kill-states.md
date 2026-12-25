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
4. a second fresh read sizes the sell to `qty_available` and never more than the trade's own lots; an option sell (this one, the stop, every exit) goes out `position_intent` `sell_to_close`, so one beyond what is held is never sent as a short opening (R37);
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
  ago, `_clock_fresh` as entries use it, unchanged here), `CALENDAR_NOT_COVERED`, `TRADE_STREAM_DOWN` (up, or down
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

**The closers' time.** Closing a late trade, or a silent engine's, starts by cancelling its stop. That is asked only
when what is left of the poll's 5 s holds the cancel, its landing and the sell, at the times the broker has just taken;
otherwise the stop rests on and the trade is worked before any other at the next poll, the oldest try first. A trade
that has waited its turn is gone on with whatever is left. Once a cancel is out the closer goes on with the trade at
every poll, until a sell is out or the stop rests again. With a read of 1.8 s and a cancel that lands after 2.5 s no poll
holds the whole of it: the lots of one, two and four such trades were without a working order for up to 13, 18 and 27 s
at a time in the tests; at ordinary speeds under 6 s.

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
