# Arming refusals: what the owner checks

When execution refuses an arming, it pages `ARM_REFUSED`. The page carries no reasons.

The 09:20 `arm-window-check` sends one more URGENT page when its list is not empty. The list is its
`arm_window_check` log line:

```
sudo systemctl start qd-execution-arm-window-check.service
journalctl -u qd-execution-arm-window-check --since "-2 min"
```

Every code is in the refusal table in `docs/engine-api.md`; this page covers the ones with an owner step.

## `CALENDAR_STALE` (at arming, or at 09:20)

Execution's held market calendar was not fetched on today's New York day. Either today's fetch failed, or a
restarted gateway has not fetched one yet.

An armed session is not affected: P-CAL 4 keeps answering from the held calendar. No new arming goes through
until a fetch succeeds.

1. **Is the fetch failing?** Look for a `CALENDAR_REFETCH_FAILED` page (or `CALENDAR_UNAVAILABLE` after a restart)
   and serve's health check `calendar_fresh`:
   `journalctl -u qd-execution --since "-10 min" | grep -i calendar`.
   - Execution tries again every 60 s (every 10 s with no calendar held).
   - A transient broker or proxy failure clears on its own.
   - Once a fetch succeeds, the same arming record goes through on the next poll. You don't need to arm again.
2. **Is it only the midnight poll?** An arming that first lands on the first poll after New York midnight is refused
   once. It goes through on the next poll, 1 to 5 s later. A single `ARM_REFUSED` page with no
   `CALENDAR_REFETCH_FAILED` page is this.
3. **Is the broker reachable?** Check that execution's other reads work, for example no `BROKER_CLOCK_UNREADABLE`
   page and the account shown on the Live page. A broker-wide outage is not something to arm into.
4. **Run the readiness check again** after the next retry: `sudo systemctl start qd-execution-arm-window-check.service`.

**If it persists past the 09:20 check (it has not cleared by the open), do not arm today.** A day the calendar
cannot be read is a day the session's close, early closes and the expiry flatten cannot be timed from today's
calendar. Leave the desk disarmed and look into the cause after the close.

## `LATCHED` with no file under `latches/`

- **Just after a start, with a trade open.** An engine that holds the trade has not sent this process a heartbeat. It
  clears at that engine's first heartbeat, and is paged `ARM_REFUSED` only when it has lasted 120 s. If it lasts, the
  engine is down: start it. Its trade keeps its stop, and is closed after 10 minutes of silence in session.
- **After a `LATCH_UNREADABLE` page.** A latch tripped and its file could not be written. It is tried at every poll. Find
  the disk or permission fault (below); the file appears once it can be written, and is then yours to clear.
  Check the disk before arming: with the disk full a restart can forget the latch.
- **A condition that still holds** after its file was removed: `docs/kill-states.md`, the standing stops.

## `LATCH_DATABASE_LOST` (pages; every arming is then refused `LATCHED`)

The lease database could not be reached for 45 s while the gateway was armed or held a trade
(`docs/kill-states.md`, DB-2 to DB-6). The gateway disarmed and began to close its trades. This page has no sound and asks
nothing of you at night: a trade it did not sell is open under its stop, and ends by the stop, the engine's exit or the
session's end. Only `DATABASE_LOST_NO_STOP` and `DATABASE_LOST_CHECK_FAILED` ring, and need a look at the broker at once.

1. **See what became of each trade.** `DATABASE_LOST_SOLD`: this rule sold it. `DATABASE_LOST_STOP_KEPT`: it is open, under
   its stop. Neither of them, and nothing rang: the database came back before a sell filled and the trade is open under
   its stop, or it ended another way (its stop, the engine's exit, the session's end), or it is a delivery, which this
   rule does not sell. `DATABASE_LOST_NO_STOP`: it may have no stop, so check its orders and position at the broker.
   `DATABASE_LOST_NO_TRADE`: none was open. A number after a code (`_2`) is the second outage since the gateway started.
   With `DATABASE_LOST_NOT_LATCHED` the latch is in memory only: free the disk, and do not restart the gateway first.
2. **Find the cause.** Why did the database stop answering, and does it answer now? Do not go on without knowing.
3. **Only then remove the latch**, with the gateway disarmed: `sudo rm /srv/quantdesk/execution/latches/database_lost`.
   Only the owner does this. Removed during an outage, it is back at the next poll that cannot
   reach the database; removed in the last seconds before the database answers again, it stays removed.
4. Arm again as usual, never the same session.

## `LATCH_UNREADABLE` (pages, and entry refusals beside `DISARMED_LATCH`)

A latch file under the data folder's `latches/` (`day`, `week`, `correlated`, `unprotected`, `stop_slippage`,
`engine_silent`, `exit_not_flat`, `sell_refused`, `held_past_close`, `blind_exits`, `database_lost`, `engine_<name>`), or the folder
itself, could not be read. That is an I/O fault, not a loss. It is still treated
as a latch so the desk fails closed: entries are refused with `LATCH_UNREADABLE` (never `LATCH_DAY` and the
rest), and an armed desk is disarmed. The disarm's journal and api record says `LATCH`, because the contract has
no reason of its own for it yet. Two things tell it apart from a loss latch:

- the page `LATCH_UNREADABLE` before `DISARMED_LATCH`;
- `LATCH_UNREADABLE` beside `DISARMED_LATCH` on every entry refusal, until the owner arms again, even once the
  file reads again. A loss-latch disarm carries `DISARMED_LATCH` and its `LATCH_<KIND>` without it. When a loss
  latch and an unreadable file are in force together the disarm is a loss; the bad file is still paged
  `LATCH_UNREADABLE`. When a restart cannot read back which it was (`disarms.json` damaged or missing: logged
  `latch_fault_unknown`), it is taken as a fault.

A standing stop whose own check failed (the page `STANDING_CHECK_FAILED`) disarms with the same mark on the entry
refusals, though every latch file reads well: the log line `standing_check_failed` names the check and the error. Do
not arm again until that check runs.

Steps:

1. **Find the file.** The `latch_unreadable` log line names every file that could not be read:
   `journalctl -u qd-execution --since "-1 h" | grep latch_unreadable`.
2. **Find the cause.** Look at disk space, permissions and the folder's owner
   (`ls -l /srv/quantdesk/execution/latches`, which the gateway sees as `/data/latches`). Do not edit a latch file to make it read.
3. **A loss latch may be under the fault.** The file that could not be read may hold a real latch for today.
   Treat the day as latched unless you know that file's content from before the fault.
4. **Arm again only once every latch file reads**, and once you would arm on that day's losses. An arming while
   a file is still unreadable is disarmed again at the next poll.

## Automatic arming: `AUTO_*` (in `arm_refused`, with the page `ARM_REFUSED`)

An arming whose `actor` is `auto.standing` was issued by the api on the owner's standing yes. Execution judges it
once, in one poll, and never again that New York day: a refusal is final for the night, and a restart never takes
or restores one. The owner's own arming is judged as before and none of these codes applies to it. The night's
record is the data folder's `auto-arm-night`; execution reports each take and each refused take to the api
(`POST /ingest/arm_taken`, schema `quantdesk/arm_taken@1`). What the api answers decides what execution holds:

| The api's answer to the report of a take | Execution |
|---|---|
| 200 | the take is noted; entries open once the confirmation is valid too |
| any other 4xx, whatever its codes: 422 `NO_SUCH_ARMING` (the api serves no such arming), 422 `ARMING_WITHDRAWN` (the api withdrew it before it heard of the take), 422 `NOT_TAKEN_BY_DEADLINE` (the api heard of the take at or after 09:59 by its own clock), an invalid document, a key not accepted | drops the arming in the poll that picks the answer up: no disarm row, no disarm report, no `auto-arm-suspended`. Pages `ARM_TAKE_REPORT_REFUSED`; the status and codes are in the log line `auto_arm_take_report_refused`. The take is never reported again; that it was let go is (below). Never taken again that day |
| a 5xx, a 408, 425 or 429, no answer (unreachable, a timeout after 3 s), anything that cannot be read | sends again after 5, 10 and 30 s, then every 60 s, until 09:59; 60 s after the take with still no answer it pages `ARM_TAKE_REPORT_FAILED`, once. Meanwhile every entry is refused with `AUTO_TAKE_UNREPORTED`, confirmed or not; at 09:59 the arming is dropped as an unconfirmed one is. So it is when the api stops serving the arming with no answer given: nothing was ever open, and that night is not judged |

Whatever is refused or let go is told as well: `taken: false` with the reasons (16 at most), again after 5, 10 and 30 s
and then every 60 s until the api answers 200 or a 4xx, up to the session's close, and by the next process when none came
before a restart. No answer to that is paged. The reasons of an arming
that had been taken: `AUTO_UNCONFIRMED` (no valid confirmation by 09:59), `AUTO_TAKE_UNREPORTED` (confirmed, but the
api never took note of the take), `ARM_TAKE_REPORT_REFUSED` (the api's 4xx), `AUTO_RESTART`. Nothing is armed then,
whatever the answer.

A report leaves on a thread of its own and no poll, exit or sell waits for it. Its answer counts from the next poll; one
that is not back after 10 s is no answer. A 200 picked up at 09:59 or later notes nothing. When the api refuses the take,
the arming is therefore let go one poll (about 2 s) after the answer came, not in the same instant; no entry is possible
in between, because the take was never noted.

**Known limit: an api that needs 6 s for each answer never arms the night.** The service waits 3 s for an answer, so it
never sees the arming. Nothing is taken, nothing is open, `ARM_SOURCE_UNREACHABLE` is paged. Arm by hand once the api
answers quickly again.

A start is not a refusal. While the only thing against the arming is that this process has not reconciled yet
(`RECONCILE_UNCLEAN`), that the lease is not its own yet (`LEASE_NOT_HELD`, up to 150 s after the start), or that the
arming was issued up to 5 s ahead of this clock, it is not judged: nothing is written, paged or told, and the next poll
looks again. The same holds for a broker account that could not be read (`ACCOUNT_UNREADABLE`) until 09:57 New York; from
then on it is a refusal. Anything else against it is judged at once. The wait ends at 09:59 New York.
An engine that holds an open trade and has not been heard since this process started is such a thing (`LATCHED`): an open
trade before the open is no state to arm in, so the automatic arming is off for the night. Arm by hand once it beats.

`ARM_REFUSED` is paged once for a refusal that stays the same, and again when the same refusal meets another night's
arming.

| Code | Meaning | Owner step |
|---|---|---|
| `AUTO_SUSPENDED` | the data folder holds `auto-arm-suspended`: a disarm, a kill, a latch, a reconcile mismatch or a restart under an automatic arming happened since the owner last switched automatic arming on. The file names the first one (`code`) and the time of the last one (`ts`): every stop counts from its own time, so a yes given between two stops ends nothing | read the file, deal with the cause, then give the standing yes again, while the service runs and can reach the api (see "A yes given before a stop" below): execution removes the file when the api shows a yes later than the file's `ts`. A kill cleared, a new day or a restart never removes it |
| `AUTO_MARK_UNREADABLE` | `auto-arm-night` could not be read (damaged, empty, no permission, not a file). An `auto-arm-suspended` that cannot be read is suspended: it refuses with `AUTO_SUSPENDED`, and only the report to the api and the console names it `AUTO_MARK_UNREADABLE` | a new standing yes does NOT clear a file with no readable time. Find the cause (disk, permissions, owner of the data folder); the file stays until the owner removes it on the host |
| `AUTO_MARK_UNWRITABLE` | the data folder could not be written, so the night could not be recorded before it was judged | disk space and permissions of the data folder |
| `AUTO_SECOND_TODAY` | an automatic arming was already judged today (taken, refused or dropped), or `auto-arm-night` is dated later than today: it was written while the clock was ahead | none: one a day. Arm by hand if wanted. A record dated ahead refuses every night up to its date: put the clock right, then remove `auto-arm-night` on the host |
| `AUTO_ISSUED_BEFORE_YES` | the arming was issued before the newest standing yes | none tonight. If the yes was not renewed after the request, look at the api's clock and at `granted_at` in `auto-arm-yes` |
| `AUTO_ISSUED_BEFORE_STOP` | the arming was issued before the last stop (`stop` in `auto-arm-yes`), also when `auto-arm-suspended` is gone by now | none tonight: the arming is from before the stop. A `stop` dated far ahead: put the clock right, then remove `auto-arm-yes` on the host |
| `AUTO_RESTART` | the service started again after today's arming had been judged. When that arming was in force, a suspended file with this `code` is written too (an earlier file keeps its own `code`); after a mere refusal there is no such file | with a suspended file, as `AUTO_SUSPENDED`; without one, none: tomorrow is not affected |
| `AUTO_ENV_NOT_ALLOWED` | the account's environment, or the record's, is not the one automatic arming exists for | none: arm by hand |
| `AUTO_PAST_DEADLINE` | read or judged at or after 09:59 New York, by this clock: nothing is taken any more | none: arm by hand |
| `AUTO_NOT_TODAY` | the record was issued on another New York date, or more than 60 s ahead of this clock | look at the api's clock and the record it serves |
| `AUTO_STATE_UNREADABLE` | the api's `auto` state gave no figures hash to hold the confirmation against | look at the api (`GET /control/state`) |
| `AUTO_NOT_GRANTED` | the api's `auto` state does not say `granted: true`, exactly | look at the api: it served an arming with no standing yes. Give the yes again if it is wanted |
| `AUTO_FIGURES_DIFFER` | a figure of the arming is larger than the one the standing yes was given for (`auto.grant_figures`), or that figure is missing or cannot be read | do not arm on it; find out why the api's arming and the yes differ, then give the yes again |
| `KILL_IN_FORCE`, `KILL_SINCE_ISSUE` | a kill is set, the kill folder cannot be read, or it changed after the record was issued or since the last poll looked at it (a kill set and cleared in between is a kill) | the kill is the owner's: clear it, then give the standing yes again |
| `ALREADY_ARMED` | an arming (the owner's) is already held | none |
| `AUTO_NOT_WIRED`, `AUTO_NOT_SERVING` | this process does not take automatic armings (a scheduled job, or a gateway built without the chain) | none for a job; for the service, a deploy fault |

Entries under an automatic arming are refused with `AUTO_UNCONFIRMED` until the confirmation file of the day
(`<date>.confirm.json` in the folder `QD_AUTO_ARM_DECISIONS` names; unset, nothing is ever confirmed) is valid. One
written before the arming was issued is not. Removed after it was found valid, entries are refused while it is gone and
open again when it is put back (only root writes there). An entry also looks at the kill folder itself: a kill, or a
change no poll has seen yet, refuses it with `KILL_SINCE_LAST_POLL`, and the next poll disarms. With no
confirmation seen by 09:59 New York, by this clock and whatever time the file carries, the arming is dropped: no disarm
row, no disarm report, no `auto-arm-suspended`, and the next night is not affected.

A kill under an automatic arming disarms it with `OWNER` and the suspended file says `KILL`: a kill is set, or was set
and cleared between two polls. A kill folder that cannot be read, or holds a file that does not belong there, stops it
too, but nobody did that: the disarm is `CONTRACT_MISMATCH` (a fault without a name of its own) and the file says
`KILL_UNREADABLE`, also when no arming was held or the service started like that. Look at the kill folder on the host
(what is in it, who owns it), put it right, then give the standing yes again. When a real kill follows, `OWNER` is
journalled as well; the file keeps the first stop's `code` and takes the kill's time.

One stop that lasts is one stop: its time is written once, when it begins, not at every poll. A yes given while a latch
or a reconcile block is still in force therefore counts, once the cause is gone. A yes given while a kill is set does
not: clearing the kill changes the kill folder, and that is a stop of its own time. Clear the kill first, then give the
yes. A restart counts whatever is in force at its first poll from that poll, and a fault found again after polls
without it (a clock that is off is checked every 30 s) counts again: the yes comes after the cause is gone.

**If you switched automatic arming on while the service was down, or while it could not reach the api, switch it on once
more when all is up again.** The service cannot tell such a yes from one given before the stop, so it does not count it.
The console goes on saying suspended; that is the sign. The same holds when you clear a kill and give the new yes within
the same two seconds: the yes is not counted (the safe side), give it again.

**A yes given before a stop never ends it, whatever any clock says.** `auto-arm-yes` in the data folder remembers the
newest yes ever read (`granted_at`), the last stop (`stop`) and whether the api was read since (`seen`). A stop is never
dated before that yes, and the yes that the first read after a stop shows is taken as older than the stop: the file's `ts`
moves up to it. So a yes given while the service was down, or could not reach the api, may have to be given again: when
the console still says suspended a minute after the yes, give it once more. With `auto-arm-yes` gone or damaged the same
happens. If a yes ever carries a time far ahead (the api's clock was wrong), a stop after it takes that time too, and a
yes with the right time does not clear it: remove `auto-arm-suspended` and `auto-arm-yes` on the host once the cause is
dealt with.

### What your own stop does tonight

- **You switch automatic arming off after tonight's arming was taken and noted:** tonight goes on to its end; only the
  later nights are off. To stop tonight as well, disarm or set a kill.
- **You disarm while the service cannot read the api:** it takes effect at the next good read. Until then the service
  takes no entry (`DISARMED_ARM_SOURCE_UNREACHABLE`), and stops and exits go on.
- **You disarm at the console and arm again by hand, and the service refuses the new arming (`ARM_REFUSED`):** nothing is
  armed. The earlier arming, automatic or yours, ended when the api served the new one, also when the new one does not
  pass. No entry goes in; what is open keeps its stop and is closed as ever. The new arming is asked again at every poll
  and counts from the moment it passes, so put the cause right or arm once more.
- **You disarm at the console on the first automatic night:** that night does not pass, also when its trade was perfect,
  and it is no fault: no page, no `auto-arm-suspended`. The next automatic night is the one-contract test again. See
  `held` at the 16:45 job below.
- **You set a kill and clear it while the service is down:** at its start the service finds the kill folder changed after
  your newest yes (`granted_at` in `auto-arm-yes`) and suspends as for any kill (`KILL`). Give the yes again once the
  service runs, also when you gave one after the kill while it was down: the stop counts from the start. With no yes on
  file it cannot know; the api refuses such a night by the same rule.

### A disarm of the service's own is told until the api answers

When the service disarms by itself it tells the api (`POST /ingest/disarm`). The api shows the desk armed until it has
heard, and refuses a new arming with `ALREADY_ARMED`. With no answer the same report goes again after 5, 10 and 30 s and
then every 60 s, one api call a poll, after the protective work and on a thread of its own. A disarm made between two
polls (the journal fails while an exit is written) goes out with the next poll, some seconds later, so in the running
service no poll, exit or sell waits for a report. Only a scheduled job sends its own at once and waits for that one
answer. What is still owed is in the data folder's `disarm-reports.json`, and the next process goes on with it.

A report leaves only in a poll that has just read which arming the api serves. While that read fails none leaves, and one
that is due is paged as one with no answer.

A fault can be found in the very poll that first reads your arming, because the poll looks at the clock before it asks
the api. You armed while the service was down and this host's clock is off, for example. That disarm belongs to the
arming the poll then reads: the api is told, and that arming never trades, also after a restart and whatever the api goes
on serving. Put the cause right and arm once more. A disarm made at any other moment before the service's first good read
belongs to the arming in its own journal; when the api then serves another one, or the journal holds none, the report is
dropped. The same holds when that poll's own read of the api failed: an arming read by a later poll may be a newer one,
so it is taken, and a clock that is still off disarms it at the next clock read, 30 s later at most.

**A limit, known and left: a crash inside that one poll.** When the service dies in the poll that finds the clock off,
before it has written that down, and the clock is right again at the restart, the next process knows of no fault and takes
the arming you made by hand. It looks at the clock itself, in its first poll.

A disarm file (`disarms.json`) that cannot be read, or that holds something else than it should, may have held a disarm: a
restart brings your arming back disarmed (`DISARMED_JOURNAL_FAILURE`), and you arm again. A new arming is taken over such a
file, paged as `DISARM_FILE_UNREADABLE`, and the file is written anew. An automatic arming stays refused after a disarm all
the same: `auto-arm-suspended` keeps it off (`AUTO_SUSPENDED`), not this file. No poll stops at it.

**Another limit, known and left: arm once more.** A report that was already on its way when you armed again, or whose poll
had read the api a moment before, can reach the api after your new arming, and the api ends whatever it holds. The
console then says disarmed a moment after you armed: arm once more. That report is not sent over an arming the service
has read since.

- `DISARM_REPORT_FAILED`: a report had no answer yet, or could not leave because the api was not read, or that file cannot
  be read. The desk IS disarmed. While the console still says armed, disarm there too; then you can arm again.
- `DISARM_REPORT_REFUSED`: the api refused the report (a 4xx). The desk IS disarmed; disarm at the console too. With a 401
  or a 403 the api refuses the sender, not the report: this host's clock is off by minutes, or the key or its scope is
  wrong. That report is kept and goes again every 60 s, so it arrives by itself once the cause is put right. After any
  other 4xx it is not sent again. A refusal only because the report is dated a little ahead of the api's clock
  (`AHEAD_OF_CLOCK`) is sent again and not paged as one.
- It is not told any more once its New York day is over, or once the api serves another arming than the one that was
  ended: the api ends whatever it holds at a disarm it hears for the first time, and that would be your new arming.

`auto-arm.lock` is the lock for these files and for the night's record: empty, and never to be removed while the service or a job runs. Whoever cannot
get it in half a second clears nothing; a stop is written without it and then written again.

### Three limits, known and left

- **The data folder is read-only when the arming is judged, then becomes writable and the service restarts the same
  morning.** The refusal (`AUTO_MARK_UNWRITABLE`) could not be recorded, so the next process judges the same arming
  afresh, with every check. If they all pass before 09:59 it is taken, though it was refused once that day.
- **The disk is full, or the file cannot be written, at the moment of a stop, and the service restarts before it could be
  written.** The stop was kept in memory only and is forgotten: with no automatic night on record as in force, nothing
  suspends the next one, and the old yes still stands. The page `AUTO_SUSPEND_UNWRITTEN` is the one sign.
- **On the first automatic night, someone removes a trade file or the `trades` folder while the service runs.** The one
  entry of that night is counted from those files, so a second one would pass. The service itself never removes either.
  Without `auto-arm-first-night` nothing is let through: a missing file counts as `pending`, and one entry a night holds.

After either of the first two (`AUTO_NIGHT_UNWRITABLE`, `AUTO_MARK_UNWRITABLE` or `AUTO_SUSPEND_UNWRITTEN`): withdraw
the standing yes at the console first, then free the disk, then restart if needed, and give the yes again when all is
well.

A start judges the night's record only once it holds the process lock: a second start beside a running gateway is
refused (`GATEWAY_ALREADY_RUNNING`) and touches neither `auto-arm-suspended` nor `auto-arm-night`.

The judgement of the night makes no read of its own: it uses the positions the end-of-day run has read
(`jobs._eod_reconcile`, `out["held"]`), both times when it read them twice, and none when one of its reads failed. A
night that did not end flat (`EOD_NOT_FLAT`) blocks the next arming by the same file as a mismatch, and the service
suspends automatic arming at its next poll for either (`RECONCILE_MISMATCH` in `auto-arm-suspended`, unless an earlier
stop is named there).

Release: the chain (`feat/auto-arm-execution`) and the gateway's calls into it (`feat/auto-arm-hooks`) are released
together only, never one without the other.

Pages of this chain: `AUTO_SUSPEND_UNWRITTEN` (a stop happened and `auto-arm-suspended` could not be written: the
service keeps trying at every poll, but a restart before it succeeds loses it, so check the disk now),
`AUTO_NIGHT_UNWRITABLE` / `AUTO_NIGHT_UNWRITTEN` (the night's record or its end-of-day verdict could not be written).

What the suspended file says is also told to the api (`POST /ingest/auto_suspended`, schema
`quantdesk/auto_suspended@1`: `suspended`, `reason_code`, `since`) at the first poll, at every change and every 60 s. It
is a report: the file is the control, and a report that fails changes nothing and is not paged. The log says
`auto_suspended_report_failed` (with the api's status and codes) when the reports start to fail and
`auto_suspended_report_recovered` when they get through again. A file that cannot be read is reported as suspended with
`AUTO_MARK_UNREADABLE`.

`flat-view.json` in the data folder is what the host's nightly decision reads for "flat, and no working order":
`positions` and `working_orders` as the broker showed them, `as_of` the time the positions came back, `ts` the time of
writing. It is written after a poll that got a new whole view of the broker, or, with a trade open, the orders and the positions
read for the closes while no whole view can be had (docs/reconcile.md), and at no other time. A file whose `as_of`
is old means the broker has not been read since (`BROKER_VIEW_STALE`, `BROKER_UNREACHABLE`), the account is not verified,
the disk does not take it (log line `flat_view_unwritten`), or the broker's answers hold a row that says nothing (no object,
no quantity that reads as a number, no client order id, or one symbol twice): then nobody knows what is held, and the host
does not arm until a whole answer has come. Never edit the file. A part of a share counts as a position. `working_orders` also counts an order this
service sent whose fate is not known yet.

The 16:45 job judges the first automatic night (`auto_night` in its log), and only after that day's close by the calendar
(a half day's too; with no calendar after 16:00 New York). Run by hand before that it judges nothing and writes nothing
about the night (`judged: false`, `SESSION_NOT_OVER`). A record still in force after the close was not seen to its end by
the service: not clean (`NIGHT_NOT_ENDED`). After a clean first night its limits (one entry, one contract) still hold to
the end of that New York day, and on every later night until you take them off (below). A night that is not clean writes
`auto-arm-suspended` with `AUTO_NIGHT_NOT_CLEAN` (a file already there keeps its own `code`) and pages
`AUTO_NIGHT_NOT_CLEAN` once that day, as a notice: nothing is armed or open because of it. Its `reasons` are in that log
line, listed below.

A clean night with a trade can still be `held` (in the same log line): it does not pass, the first night's limits stay,
and nothing is paged or suspended, because it is no fault.

- `OWNER_DISARMED`: the api ended the arming before its time: your disarm or your kill, between the take and the
  session's end. The night's record says `owner_disarmed`, from the poll at which the api stopped serving the arming, and
  it stays for that night, also when you arm by hand after it. A night with a kill is not clean either: the marker says
  `KILL`. The journal has no row of it: its `disarm` rows are the service's own
  stops, and each of today's is a fault. Switching automatic arming off after the noted take is no disarm: that night can
  pass.
  A latch that trips after your disarm, in a close of the service's own, is a fault of the service all the same: it leaves
  `auto-arm-suspended` (and a `LATCH` row, when lots are still held as the latches are judged), the night is not clean,
  and automatic arming stays off until the cause is fixed and you switch it on again.
- `NOT_SEEN_TO_ITS_END`: the service did not see the api serve the arming up to its end, so you may have disarmed. The
  api could not be read at the close (one lost read just before it or just after it is enough), or your yes was over and
  the last good read was more than 30 s before the end, or the api stopped serving it in the last 5 s and your yes was
  over too. What stays unseen: your yes was already over and you disarm between the last good read (30 s before the end at
  most, two in a normal night) and the end. Such a night can pass.
- `RESULT_UNKNOWN`: a trade of that day was sold and the broker has not told for how much (`FILL_PRICE_MISSING` was paged). Look
  the price up at the broker. Nothing has to be cleared: the next night is judged for itself.

If the service restarts after your disarm and before it has read it, it finds the arming in force on its own record: that
is a restart under an automatic arming, a fault as ever (`AUTO_RESTART`), and the night is not clean.

### One entry a night, also after a clean first night

Accepted by the owner on 26 December 2026: one entry a night, every night, until he takes it off.

**One entry a night**, of one contract, on every automatic night, also after a clean first night, until you take the cap off.
Not one at a time: after the first entry, filled, sold, withdrawn or never found at the broker, every
other one is refused with `AUTO_FIRST_NIGHT_ONE_ENTRY` to the end of that New York day, across a restart too.

- **Where:** `/srv/quantdesk/policy/auto-arm-cap` on the host, the one word `off` in it. The folder is yours: root writes
  it, with your `sudo`, and the order service sees it read-only. The order service never writes the file; the api and the
  engines do not have the folder.
- **Take it off:** `echo off | sudo install -m 0644 -o root -g root /dev/stdin /srv/quantdesk/policy/auto-arm-cap`
- **Put it back:** `sudo rm /srv/quantdesk/policy/auto-arm-cap`
- **When:** for automatic arming the file is asked as the arming is taken, so it counts from the **next** one, never in the middle
  of a night. Put back, the cap holds at once. `capped` in the data folder's `auto-arm-night` says how tonight was taken.
- **In doubt it stays on:** no file, an empty one, any other word, a link, no plain file, a file or a folder the service
  cannot read.
- It lifts nothing before a first night has passed, and nothing on that night's own day. It changes no verdict: what is
  judged, what makes a night not clean and what then stays off are the same with it and without it.
- **Going back to an order service from before this cap:** it reads the night's record, but knows no cap after a clean first
  night: from the next automatic arming on it takes more than one entry. Withdraw the standing yes first.
- **An arming you make by hand has the same limit:** one entry a New York day, of one contract (one share, for a stock),
  counted together with the entries of an automatic arming of that day. Your own figures (positions, budget, loss for a
  trade and for the day) and the engine's own limits hold beside it.
- **For every arming, an entry is also refused, with the same code,** while a trade of the order service is open from any
  day, or the broker shows any position or any working buy, also one that is not ours (shares you were delivered are a
  position). The same when the order service cannot list its trade files or cannot read a row of the broker's answer.
- **The file for an arming by hand** is asked at every entry: put there, it counts at once, also for an arming already in
  force. It needs a clean first night of automatic arming on record there too: where automatic arming has never run, the
  limit stays, file or no file.
- **It holds entries only.** Selling, a stop, a stop that is raised, a cancel and every kill go through as ever.
- **The rehearsal's evidence does not show it:** `auto_first_night` with `passed` says that a first night was clean. It does
  not say that the cap is off.

The reasons of a night that is not clean:

- `SUSPENDED`: something stopped automatic arming between the take and the judgement. A new yes switches it on again for
  the next night, but this night stays not clean, so the first night's limits stay too.
- `PROTECT_MISSING`: a stop was found missing at the broker that day, even if it was placed again.
- `POSITIONS_UNREADABLE`: the end-of-day run could not read the positions.
- `PAGE_LOST`, `PAGE_LOSS_NOT_KNOWN`: an urgent page of that day was lost or still waits, or it cannot be told. A damaged
  line in `pages.jsonl` counts only until a line of an earlier day follows it, and a waiting page only on its own day; one
  with no readable time counts every night until it is sent or removed.
