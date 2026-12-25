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
- **A condition that still holds** after its file was removed: `docs/kill-states.md`, the standing stops.

## `LATCH_DATABASE_LOST` (pages; every arming is then refused `LATCHED`)

The lease database could not be reached for 45 s while the gateway was armed or held a trade
(`docs/kill-states.md`, DB-2 to DB-6). The gateway closed its trades, or left them under their stops, and disarmed.

1. **Look at the broker first.** With `DATABASE_LOST_NO_STOP` a trade may have no stop: check its orders and position
   there now. With `DATABASE_LOST_STOP_KEPT` the trade is still open, under its stop. `DATABASE_LOST_SOLD`: it was sold.
   `DATABASE_LOST_NO_TRADE`: none was open. A number after a code (`_2`) is the second outage since the gateway started.
   With `DATABASE_LOST_NOT_LATCHED` the latch is in memory only: free the disk, and do not restart the gateway first.
2. **Find the cause.** Why did the database stop answering, and does it answer now? Do not go on without knowing.
3. **Only then remove the latch**, with the gateway disarmed: `sudo rm /srv/quantdesk/execution/latches/database_lost`.
   Only the owner does this. Removed during an outage, it is back at the next poll.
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
