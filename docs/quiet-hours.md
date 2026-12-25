# Quiet hours (`QD_QUIET_HOURS`, `quiet.py`)

In the owner's quiet hours the phone makes a sound only for a danger: a trade may be open **and** the system cannot
protect it or cannot close it. Every other page is still sent, on the same channels, without sound, and is read later.

**The setting.** `QD_QUIET_HOURS` is `HH:MM-HH:MM Area/City`, exactly: the start (in), the end (out) and an IANA time
zone with an area and a city, for example `22:00-07:00 Europe/Berlin`. A zone without a slash (`UTC`, `EST`) is not
usable, and neither are more than 12 hours on the clock (`07:00-22:00` is a start and an end the wrong way round). It
has no default. Missing, malformed, not usable, a start equal to the end, or a time zone that does not exist: there are
no quiet hours, and every page is core's own request, byte for byte. The hours follow the wall clock of the zone, both
daylight-saving changes included. The start logs `quiet_hours` with a `state`: `on`, `unset`, `unreadable` (not one of
the above, or not usable), or `not_set` (core's channels could not take the rule, and every page rings; or there is no
pager, and no page goes out at all), and with `quiet_now`: true when the state is `on` and these are quiet hours, false
otherwise. Never the hours or the zone. A clock that cannot be read means that the page rings.

**What a silent page is.** Pushover priority -1, with nothing repeated, and Telegram without a notification sound. Its
text still says `URGENT` (or `ALERT`, `NOTICE`): on Pushover as always, on Telegram after core's own word for a silent
message: `QuantDesk INFO: URGENT, sent without sound: ...`. **Nothing else changes.** It is still a priority-5 page
with its 60 s marker, its spool and its ledger line, and when it is lost entries go off (`PAGE_LOST`, W2).

**What rings** (`quiet.RINGS`), while a trade may be open:

| The trade | Codes |
|---|---|
| has no stop, or it is not known | `NO_KNOWN_STOP` (for a minute, whatever the reason), `NO_STOP_ORDER_UNKNOWN`, `DATABASE_LOST_NO_STOP`, `PROTECT_MISSING`, `UNPROTECTED_NO_ROOM`, `H1_PROTECTION_TIMEOUT`, `LATCH_UNPROTECTED`, `PROTECTED_SHORTFALL` and `STOP_UNDERSIZED` (some lots without a stop), `STOP_LIMIT_UNFILLED` (reached, not filled) |
| cannot be closed, or is not one the system manages | `SELL_REFUSED_REPEATEDLY`, `FLATTEN_LADDER_EXHAUSTED`, `FLATTEN_NOT_FLAT`, `CLOSE_NOT_KNOWN`, `CANNOT_CLOSE` (no sale could be sent for five minutes), `EOD_NOT_FLAT`, `SHORT_POSITION`, `UNKNOWN_POSITION`, `SHORT_DELIVERY`, `OPTION_DELIVERY` (stock is held, and nothing can protect it before the open), `PROTECT_FAILED_CLOSING` (bare while it is closed), `LATCH_EXIT_NOT_FLAT`, `LATCH_HELD_PAST_CLOSE` |
| is not known to a job | `EOD_POSITIONS_UNREADABLE`, `DNE_SWEEP_FAILED` |

Numbers may follow a code: a trade's (`_T3`), a second outage's (`_2`).

**What is silent** (`quiet.SILENT`, and `quiet.SILENT_FAMILIES` for codes with a reason after a fixed word), each with
one word why. **A code on neither list rings as a listed one does:** nobody decided it, so it is not known to be
harmless. `test_qp_every_page_code_is_on_the_ringing_list_or_is_written_down_as_silent`
(`tests/unit/test_quiet_pages_codes.py`) reads the codes from `src` and fails for one that is on neither, so that a page
that comes with another branch is decided before it is merged. It sees the usual ways to raise a page (a literal, a
constant, a local name, a function that hands its code on). It does not see all of them: not a code out of a dict, for
example, nor one passed through `getattr`, `*args` or a lambda. A page it misses rings while a trade may be open.

`FLATTEN_DEFERRED` (no quote, or a halt) is silent: the stop rests and the close is tried at every poll;
`FLATTEN_FAILED` too. When such a close goes on for five minutes, `FLATTEN_NOT_FLAT` rings. Core's own notices
("Pushover did not accept a page") are silent.

**`NO_KNOWN_STOP`** (`risk/trade_watch.py`). For 60 s in a row a trade held more **lots** than the stops **known** to
rest and the sells **known** to work have between them. Known is what a good read of the broker, or its stream, last
said of an order of the trade, with no cancel of ours asked for it since. So it is silent when the broker is lost while
the stop was seen resting, and while reads go on showing a stop whose cancel does not land. It rings for a stop or a
sell whose send was not answered, a rate limit (the broker's or the gateway's own), a stop whose cancel was asked while
the sell after it is in doubt, a save that fails, a process that has not read the broker since it started, and a stop
that the last list of open orders does not have, shows as no longer resting, or has for fewer lots (then for the
others), though the positions read after that list failed. A sell covers its lots until 60 s after its own time limit
(`sell_timeout_s`, 10 s): one that is still there then is stuck, whatever its price; its age is counted over a restart
too. An answer to a send is no read: a broker lost in the two seconds between a stop's answer and the next read rings.

An **entry on its way** counts as held and uncovered for all it has not bought, because it may be filled, and a filled
option entry has no stop at all. Its minute runs from the last look at which a list of open orders with it, a lookup or
an event of the stream said what it is. So an entry that works or rests is silent for as long as the broker answers,
and one whose send got no answer, or that was on its way when the broker went dark, rings after a minute. One known to
have ended, known absent or refused is nothing.

The minute runs on the monotonic clock from the last look (two in each poll) that knew every lot covered; it rings at
the end of the first poll a minute after that. No save, latch or note is asked, and it goes on when a poll raises. A
trade rings once, and again only when stops for every lot were known in between; the end is told (a silent `cleared`).
A process tells the end once for each trade at its first look that knows a stop for every lot, because the page may be
one of the process before it, and core would hold back a second one in the same half hour. A normal exit that works to
its time limit and is asked again, a part exit, an entry that fills in parts, a stop raise and a flatten between its
price steps put a stop or a sell there within the minute, and are silent.

**A gateway that starts again faster than a minute** rings too. Since when each trade is bare is written to
`/data/bare_since.json` when it turns bare or covered, not at each poll, and after the pages (`risk/bare_times.py`). A
start that finds the trade bare, and the kept time a minute old, rings at the end of its first poll. A file that is
torn or of another New York day, a trade that is gone, or a time still to come counts as nothing kept.

**Delivered stock** (`risk/loose_stock.py`). Lots of an option delivery that are in no trade have no stop, and count as
bare while a session is on, or while nobody can say that none is: with no calendar no stop is sent for them, and a
second delivery of a stock that has its trade already gets none. They ring `NO_KNOWN_STOP` without a trade's number (a
second stock `NO_KNOWN_STOP_2`), once a session.

**No page stands behind a disk.** A page and the end of one go to core's pager first, which is memory only; the log
line, the ledger line and a trade's new number are written after it. The pages of this section go out when the poll has
sent its stops and sells, and what they write comes last of all. A log that fails (a broken stdout) ends no poll and
keeps no page.

**`FLATTEN_NOT_FLAT`** (`risk/own_flatten.py`). A close of the gateway's own (kill state 3, the session's end, the
expiry flatten) that began 300 s ago with the trade still held is paged, whatever kept it from filling: no quote, no
bid, a halt, an error, or price steps that ran out. It goes out at the end of a poll, and is judged by the time at
which that poll asked which closes are due. It counts from the first poll at which the rule applied to the trade, also
when that poll had no usable view of the broker. The start is kept with the trade over a restart; one that could not be
saved is counted from the restart. When the rule no longer applies (a kill lowered below 3) nothing is being closed:
the start is dropped, a page sent for it is told to be over, and a later close has a start and a page of its own. A
kill file that cannot be read does not end the count, nor does a close of today that is not known. Kill state 3 counts
only for the engines' trades, as it closes no others (a delivery is closed at the session's end). **Once for each
start, and once for each process:** what was paged is remembered in memory only, because a page can die in the memory
of the process that raised it.

**`CLOSE_NOT_KNOWN`** (`risk/trade_watch.py`). For 300 s of the running process a trade was held and neither the
calendar nor the broker's clock gave today's close, so the gateway cannot close it at the session's end. A day for
which the calendar has no session is known. `CALENDAR_MISSING_TRADE_OPEN` tells the missing calendar at once and is
silent: the broker's clock may still give the close, and this page follows when it does not.

**`CANNOT_CLOSE`** (`risk/trade_watch.py`). For 300 s in a row a trade was held and no sale could have been sent,
whoever asks for one: the poll found that the lease is not ours, or no view of the broker it may act on (the test after
which it raises `BROKER_VIEW_STALE`), or it ended before it knew. One reason may follow the other. One poll that could
sell, or nothing held, ends the count and the page. The stop may rest all the while. `LEASE_LOST` and
`BROKER_VIEW_STALE` tell the same at once and stay silent, because most losses are short. It is paged once a day while
it lasts. Since when is kept in `/data/bare_since.json` too, so a gateway that starts again and again without the lease
rings; a process that finds the file of one before it tells the end once, when it could sell, whatever that file says,
because the one before may have paged and died. It asks no lease, database or file to go out.

**A latch at a start** (`risk/trade_watch.py`). A latch whose page rings and that stood when the process started is
paged once by that process while a trade is held, for the same reason: its file says nothing about whether its page got
out. A latch file that cannot be read stands. `LATCH_UNPROTECTED` is about a trade without a stop: a start that knows a
stop for every lot does not page it, and the minute of `NO_KNOWN_STOP` tells what comes after. It asks the lists, so
the latches of other branches are covered when they join, and one on neither list too.

Core holds back a page with the same key that a channel took in the same half hour, so a restart does not ring twice for
a page that did get out. These are pages only: no order, price, step or time of a poll depends on them
(`test_qp_the_orders_are_the_same_with_...`).

**May a trade be open?** (`Gateway.may_hold`) Yes, unless a view of the broker at most 30 s old shows no position and
no trade of ours is active; an entry not settled yet may have filled, so it counts. It is read from memory, without the
gateway's lock and without a call, so it neither waits for a poll nor holds one up. Anything that cannot be read is a
yes. A scheduled job never polls, so its pages that are not on the silent list always ring, trade or no trade.

**Decided once, when the page is raised, and kept in its key.** Core's threads deliver the page, some of them later and
from the spool. They read only the message and the clock.

- A code of the silent list has the key it always had (`<code>:<New York date>`) and is silent in the hours by its code.
- Any other code raised while a trade may be open has the key it always had, and rings, also when it gets through later
  and nothing is held any more.
- Any other code raised while nothing is held has `@quiet` after the key. If a trade is then opened and the page is
  raised again the same night, it goes out once more under the plain key and rings: neither the gateway's once-a-day
  rule nor core's 30-minute one holds it back. One resolve ends both.
- A key of any other shape rings.

The plain key is what the host's evening command reads out of core's delivery latches. It passes over a marked one, so
the mark is kept for the one case that needs it. Each page sent is one ledger line, with the bare code.

The hours are asked when a page is sent, not when it is raised: a page spooled in the hours and sent after them goes as
core sends it, and one spooled before them and sent in them makes no sound.

## Named limits

- **A broker that is dark while a stop was last seen resting makes no sound for about five and a half minutes.** The
  last good read showed the stop, and when the broker itself ends it in the dark nothing can tell: `NO_KNOWN_STOP` and
  `BROKER_UNREACHABLE` (after 60 s) make no sound. The view may be acted on for 30 s, and `CANNOT_CLOSE` rings 300 s
  after that, once. With a normal session and a broker dark from the open on, `DNE_SWEEP_FAILED` rings at 14:57 New
  York time (63 minutes before the close) and `FLATTEN_NOT_FLAT` at 15:55 as well
  (`test_qp_a_dark_broker_rings_at_the_day_s_two_times_that_need_it`). What rings in the dark after a minute: a
  restart; a stop that a read, the stream or the list of open orders showed gone before it; an entry on its way; and a
  sell that was working, once it is stuck.
- **A poll that is already stuck cannot ring.** When the disk hangs in a save that the poll itself needs (the journal,
  a trade's file, the read of a file), or a call never returns, nothing after it runs, no page either. Only a check
  from outside can tell. The same holds for what comes after a page whose ledger line hangs (a second page, or a sell
  of the same poll that follows the page): that page has rung. A page raised in the middle of a poll, as a latch's is,
  can hold back the stop or the sell after it in this way; the journal of the orders lies on the same disk, so a disk
  that hangs stops those anyway. A process that is killed inside its first poll, every time, never rings either,
  because these pages go out at the end of a poll: again only the outside check can tell.
- **`CANNOT_CLOSE` asks whether a sale could be sent, not whether one would arrive.** With the lease and good reads,
  sends that the broker refuses or never answers do not count: `SELL_REFUSED_REPEATEDLY` and `FLATTEN_NOT_FLAT` tell of
  those, once something is being sold. One good poll in five minutes keeps it silent, and a poll that raises after it
  knew that it could sell counts as good: when a close of the gateway's own is due, `FLATTEN_NOT_FLAT` rings. It asks
  for no session either: a trade held over the night rings five minutes after the lease or the broker is lost, though
  the market is closed. A lease that cannot be renewed because its store is away still allows sales for up to 110 s,
  and the count begins at the first renewal that failed.
- **An expiry sweep that cannot verify the account makes no sound.** The job's own page, `ACCOUNT_UNVERIFIED`, is
  silent, also on a day on which an option expires; the trade is watched by the gateway's pages, and if the gateway is
  down as well nothing here rings and only the outside check can tell.
- **Delivered stock without a stop is told, not protected.** With no calendar, or for a second delivery of the same
  stock, the gateway sends no stop. That is older than these pages; the owner closes or protects the stock.
- **A delivery sold at the session's end can ring falsely.** When the sale fills within one poll, the gateway opens the
  delivery again in that poll, from the positions it read before the sale, as a trade nobody holds.
  `LATCH_UNPROTECTED`, `NO_KNOWN_STOP` and `FLATTEN_NOT_FLAT` then ring though nothing is open. That is older than
  these pages and not cured here; the engines' trades are not touched by it.
- **A stop-limit order that the price jumped over rests and is counted as a stop.** `NO_KNOWN_STOP` is silent for it;
  `STOP_LIMIT_UNFILLED` rings when a last price says that the stop was reached, and not while there is no such price or
  the symbol is halted. The engines send plain stops today; one that sends a stop-limit has to look at this first.
- **A sell taken back between the read of the open orders and the look still counts for that one look.** The list was
  read before the cancel, so the minute can begin one view later, and not more.
- **The time since a trade is bare is kept as well as it can be.** Nothing forces it to the disk, so a host that dies
  may lose it, and the minute then begins at the start. A write that failed when the trade turned covered leaves the
  older time: a start in the dark then rings at once.
- **`PROTECT_MISSING` can ring for a stop that is back seconds later.** It is paged when the stop is found missing, and
  the stop is put back in the same poll where that works. It rings all the same, because there are ways on from there
  with no other page at that time: the stop is refused by the guard (`STOP_REFUSED_BY_GUARD`), the position read lags
  the fill (`FLAT_READ_LAGGING`), or the send of the new stop is not known to have arrived. Those are notes on the
  trade only.
- **`STOP_UNDERSIZED` can ring the same way,** for a stop that covers every lot again seconds later. It is a warning
  (priority 3), and core sends those to Telegram only: it makes a sound there, and nothing goes to Pushover.
- **An option whose flatten runs out of price steps has no page of its own.** `FLATTEN_LADDER_EXHAUSTED` is for a stock.
  When the gateway closes by itself, `FLATTEN_NOT_FLAT` rings after five minutes. When an **engine** asked for the exit
  or the flatten, `LATCH_EXIT_NOT_FLAT` rings five minutes after the first ask
  (the `exit_not_flat` latch, which comes with the standing latches). Until that is merged nothing does. **At assembly
  `test_qp_joined_an_option_an_engine_cannot_flatten_rings_five_minutes_on_though_its_price_steps_ran_out`
  (`tests/unit/test_quiet_pages.py`) must run and pass.** It is skipped while `exit_not_flat` is not in
  `risk/latches.py` `STANDING`; skipped after the merge means that the page is missing.
- **A trade can ring twice for one close.** `LATCH_EXIT_NOT_FLAT` counts from an engine's ask and `FLATTEN_NOT_FLAT`
  from the gateway's own close. A trade that an engine asked to close, and that the session's end then closes, can get
  both. Leaving the second one out is for after the standing latches are merged.
- **An entry whose send was lost rings though the broker answers.** `NO_KNOWN_STOP` counts it from the send, and a lookup
  that finds nothing is no answer: it is known absent only after 120 s (`Resolver.WINDOW`). So it rings at 60 s, and
  the end is told at 120 s when the order never arrived. One the broker **refused** (a 4xx) is taken as nothing at once,
  though the gateway goes on looking for it over the same 120 s.
- **A bare trade can ring twice.** `NO_KNOWN_STOP` rings beside `LATCH_UNPROTECTED` or `PROTECT_MISSING`, and beside
  `STOP_UNDERSIZED` when the resize takes a minute. Two rings are accepted. For a gap in which nothing else is paged it
  is the only one.
- **A danger spooled while both channels were down waits behind the silent pages spooled before it:** core sends one page
  of a spool every five seconds, in order (105 s were seen behind 20 silent ones).
- **A danger more than 10 minutes old when it gets through rings once,** not until it is acknowledged (core's rule).
- **`Etc/GMT+10` is accepted and means the opposite of its sign** (ten hours behind UTC). The start's log line shows it:
  `quiet_now` is not what it should be at that hour.
- **A silent condition that goes on into the day does not ring that day.** It was paged in the night, and most pages go
  out once a day (or once until the condition ends). The phone shows it without sound; it is there to be read.
- **`FLATTEN_NOT_FLAT` counts the three closes above and no other.** When a trade that cannot be protected is given up,
  the gateway calls `flatten` directly: that close is not counted, and has a ringing page of its own
  (`PROTECT_FAILED_CLOSING`). The standing latches (`ENGINE_SILENT`) and the
  database rule (`DATABASE_LOST`) bring closes of their own. `test_qp_every_close_the_gateway_begins_itself_is_one_that_is_counted`
  (`tests/unit/test_quiet_pages_flatten.py`) fails for each when they are merged, until it is decided whether they
  count or what rings instead.

## Decided for the branches not merged yet

To copy at assembly. `quiet.RINGS` takes the first row and `quiet.SILENT` the next ones; `PLACES` is in
`tests/unit/test_quiet_pages_codes.py`. Until a code is copied it rings. A code added to `RINGS` also goes into
`LISTED` (`tests/unit/test_quiet_pages.py`). A code on a list that no merged branch raises fails the tests of
`tests/unit/test_quiet_pages_codes.py` unless it is in `COMING` there, and one that is raised fails them until it is
taken out of `COMING`. `EXIT_STOP_UNCONFIRMED` (the exit waits for its stop's cancel) is on the silent list already, in
that way.

| Where | Codes | Word |
|---|---|---|
| `RINGS` | `LATCH_SELL_REFUSED`, `DATABASE_LOST_CHECK_FAILED` (the rule that protects a trade in an outage has itself failed), `FLATTEN_NOT_FLAT` (already here) | |
| `SILENT` | `LATCH_BLIND_EXITS`, `LATCH_ENGINE_SILENT`, `LATCH_DATABASE_LOST` | latch |
| `SILENT` | `STANDING_CHECK_FAILED` (it disarms; the stop rests), `ORDER_LIST_UNREADABLE` (`NO_KNOWN_STOP` rings for a bare trade) | retried |
| `SILENT` | `DATABASE_LOST_NOT_LATCHED` | entries |
| `SILENT` | `DATABASE_LOST_NO_TRADE`, `DATABASE_LOST_SOLD`, `DATABASE_LOST_STOP_KEPT` | told |
| `SILENT` | `DISARM_REPORT_REFUSED` (as `DISARM_REPORT_FAILED`, here already), `TRADE_FILE_UNWRITABLE`, `EOD_BLOCK_UNWRITTEN`, `EOD_RECONCILE_FAILED` (`EOD_NOT_FLAT` and `EOD_POSITIONS_UNREADABLE` ring by themselves) | record |
| `SILENT` | `ARM_TAKE_REPORT_FAILED`, `ARM_TAKE_REPORT_REFUSED`, `AUTO_NIGHT_UNWRITABLE`, `AUTO_NIGHT_UNWRITTEN`, `AUTO_SUSPEND_UNWRITTEN`, `AUTO_NIGHT_NOT_CLEAN` | entries |
| `PLACES` | `("jobs.py", "_eod_reconcile", "code")` | the policy's reasons, as the service pages them at its start |
