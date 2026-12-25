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
| has no stop, or it is not known | `NO_STOP_ORDER_UNKNOWN`, `DATABASE_LOST_NO_STOP`, `PROTECT_MISSING`, `UNPROTECTED_NO_ROOM`, `H1_PROTECTION_TIMEOUT`, `LATCH_UNPROTECTED` |
| cannot be closed, or is not one the system manages | `SELL_REFUSED_REPEATEDLY`, `FLATTEN_LADDER_EXHAUSTED`, `EOD_NOT_FLAT`, `SHORT_POSITION`, `UNKNOWN_POSITION` |
| is not known to a job | `EOD_POSITIONS_UNREADABLE`, `DNE_SWEEP_FAILED` |

A code that is on no list is sent without sound, so a new page for a trade that cannot be protected or closed must be
added there. Core's own notices ("Pushover did not accept a page") are silent.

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
