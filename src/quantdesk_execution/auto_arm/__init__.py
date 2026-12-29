"""Automatic arming, the order service's side: what it does with an arming the api issued under the owner's
standing yes, and every way it keeps the next night off after a stop.

    chain        the one object the gateway holds (`Chain`): the take, the stops, the confirm lock, the first night
    take         the rules of the take that need only the record, the kill folder and the clock
    night        the night's record: the one try, on the disk before anything is judged
    marker       the suspended marker: written at every stop, read as suspended when it is there or unreadable
    suspended    the marker told to the api: a report at the first poll, at every change and every 60 s
    confirm      root's dated confirmation file and the 09:59 New York deadline
    first_night  the first-night state and the one-entry count from the trade files
    flat_view    the broker's last good read in counts, under its own time, for the host's nightly decision
"""

from quantdesk_execution.auto_arm import confirm, first_night, flat_view, marker, night, suspended, take
from quantdesk_execution.auto_arm.chain import DROP, KILL, KILL_UNREADABLE, KILLS, ONE_ENTRY, Chain
from quantdesk_execution.auto_arm.take import is_auto, raw_is_auto

__all__ = [
    "DROP",
    "KILL",
    "KILLS",
    "KILL_UNREADABLE",
    "ONE_ENTRY",
    "Chain",
    "confirm",
    "first_night",
    "flat_view",
    "is_auto",
    "marker",
    "night",
    "raw_is_auto",
    "suspended",
    "take",
]
