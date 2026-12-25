# Quiet hours (`QD_QUIET_HOURS`, `quiet.py`)

In the owner's quiet hours the phone makes a sound only for a danger: a trade may be open **and** the system cannot
protect it or cannot close it. Every other page is still sent, on the same channels, without sound, and is read later.

**The setting.** `QD_QUIET_HOURS` is `HH:MM-HH:MM Area/City`, exactly: the start (in), the end (out) and an IANA time
zone, for example `22:00-07:00 Europe/Berlin`. It has no default. Missing, malformed, a start equal to the end, or a
time zone that does not exist: there are no quiet hours, and every page is core's own request, byte for byte. The
hours follow the wall clock of the zone, both daylight-saving changes included. The start logs `quiet_hours` with a
`state`: `on`, `unset`, `unreadable`, or `not_set` (core's channels could not take the rule, or there is no pager;
every page rings). Never the hours or the zone.

**What a silent page is.** Pushover priority -1, with nothing repeated, and Telegram without a notification sound. Its
text still says `URGENT` (or `ALERT`, `NOTICE`): on Pushover as always, on Telegram after core's own word for a silent
message: `QuantDesk INFO: URGENT, sent without sound: ...`. **Nothing else changes.** It is still a priority-5 page
with its 60 s marker, its spool and its ledger line, and when it is lost entries go off (`PAGE_LOST`, W2).

**What rings** (`quiet.RINGS`), while a trade may be open:

| The trade | Codes |
|---|---|
| has no stop, or it is not known | `NO_STOP_ORDER_UNKNOWN`, `DATABASE_LOST_NO_STOP`, `PROTECT_MISSING`, `UNPROTECTED_NO_ROOM`, `H1_PROTECTION_TIMEOUT`, `LATCH_UNPROTECTED`, `PROTECTED_SHORTFALL` (some lots without a stop), `STOP_LIMIT_UNFILLED` (reached, not filled) |
| cannot be closed, or is not one the system manages | `SELL_REFUSED_REPEATEDLY`, `FLATTEN_LADDER_EXHAUSTED`, `EOD_NOT_FLAT`, `SHORT_POSITION`, `UNKNOWN_POSITION`, `SHORT_DELIVERY`, `PROTECT_FAILED_CLOSING` (bare while it is closed), `LATCH_EXIT_NOT_FLAT`, `LATCH_HELD_PAST_CLOSE` |
| is not known to a job | `EOD_POSITIONS_UNREADABLE`, `DNE_SWEEP_FAILED` |

Numbers may follow a code: a trade's (`_T3`), a second outage's (`_2`). Every other code is sent without sound, and is
written down with one word why in `tests/unit/test_quiet_pages_codes.py`
(`test_qp_every_page_code_is_on_the_ringing_list_or_is_written_down_as_silent`). That test reads the codes from `src`
and fails for one that is on neither list, or whose code it cannot work out, so a page that comes with another branch
is decided before it is merged. `FLATTEN_DEFERRED` (no quote, or a halt) is on the silent one: the stop rests and the
close is tried at every poll. Core's own notices ("Pushover did not accept a page") are silent.

**May a trade be open?** (`Gateway.may_hold`) Yes, unless a view of the broker at most 30 s old shows no position and
no trade of ours is active; an entry not settled yet may have filled, so it counts. It is read from memory, without the
gateway's lock and without a call, so it neither waits for a poll nor holds one up. Anything that cannot be read is a
yes. A scheduled job never polls, so its listed pages always ring.

**Decided once, when the page is raised, and kept in its key.** Core's threads deliver the page, some of them later and
from the spool. They read only the message and the clock.

- A code off the list has the key it always had (`<code>:<New York date>`) and is silent in the hours by its code.
- A listed code raised while a trade may be open has the key it always had, and rings, also when it gets through later
  and nothing is held any more.
- A listed code raised while nothing is held has `@quiet` after the key. If a trade is then opened and the page is
  raised again the same night, it goes out once more under the plain key and rings: neither the gateway's once-a-day
  rule nor core's 30-minute one holds it back. One resolve ends both.
- A key of any other shape rings.

The plain key is what the host's evening command reads out of core's delivery latches. It passes over a marked one, so
the mark is kept for the one case that needs it. Each page sent is one ledger line, with the bare code.

The hours are asked when a page is sent, not when it is raised: a page spooled in the hours and sent after them goes as
core sends it, and one spooled before them and sent in them makes no sound.

## Named limits

- **`PROTECT_MISSING` can ring for a stop that is back seconds later.** It is paged when the stop is found missing, and
  the stop is put back in the same poll where that works. It rings all the same, because there are ways on from there
  with no other page at that time: the stop is refused by the guard (`STOP_REFUSED_BY_GUARD`), the position read lags
  the fill (`FLAT_READ_LAGGING`), or the send of the new stop is not known to have arrived. Those are notes on the
  trade only.
- **An option whose flatten runs out of price steps has no page of its own.** `FLATTEN_LADDER_EXHAUSTED` is for a stock.
  When an **engine** asked for the exit or the flatten, `LATCH_EXIT_NOT_FLAT` rings five minutes after the first ask
  (the `exit_not_flat` latch, which comes with the standing latches). Until that is merged nothing does. **At assembly
  `test_qp_joined_an_option_an_engine_cannot_flatten_rings_five_minutes_on_though_its_price_steps_ran_out`
  (`tests/unit/test_quiet_pages.py`) must run and pass.** It is skipped while `exit_not_flat` is not in
  `risk/latches.py` `STANDING`; skipped after the merge means that the page is missing.
- **That latch does not count a flatten the gateway began itself** (kill state 3, the session's end): it runs from an
  engine's ask. For an option such a close can go on failing with the stop at rest and no sound, until
  `LATCH_HELD_PAST_CLOSE` rings after the close.
