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
