"""Central Time rules for typed dates and times.

People type a wall clock time with no offset. Twice a year that is a problem:
one hour in March doesn't exist, and one hour in November happens twice. Both
cases have to go back to the person instead of being guessed.
"""

from datetime import timezone
from zoneinfo import ZoneInfo

from django.utils import dateformat

CENTRAL = ZoneInfo("America/Chicago")


class NonexistentTime(ValueError):
    """The clocks skipped this time when daylight saving started."""


class AmbiguousTime(ValueError):
    """This time happened twice when daylight saving ended, so it needs an offset."""


def _candidates(wall_clock):
    return [wall_clock.replace(tzinfo=CENTRAL, fold=fold) for fold in (0, 1)]


def to_utc(wall_clock, zone_name=""):
    """Turn a wall clock time into a UTC instant. zone_name is CDT or CST, and only matters for a repeated hour."""
    first, second = _candidates(wall_clock)
    if first.utcoffset() == second.utcoffset():
        return first.astimezone(timezone.utc)
    if first.astimezone(timezone.utc).astimezone(CENTRAL).replace(tzinfo=None) != wall_clock:
        raise NonexistentTime
    for candidate in (first, second):
        if candidate.tzname() == zone_name:
            return candidate.astimezone(timezone.utc)
    raise AmbiguousTime


def zone_name_if_ambiguous(instant):
    """CDT or CST if this instant falls in the repeated hour, or an empty string."""
    local = instant.astimezone(CENTRAL)
    first, second = _candidates(local.replace(tzinfo=None, fold=0))
    return local.tzname() if first.utcoffset() != second.utcoffset() else ""


def describe(instant, layout="M j, Y, g:i A"):
    """Write an instant out in Central Time, always ending in CDT or CST.

    Django's own T format goes blank in the repeated hour, which is the one hour it matters most.
    """
    local = instant.astimezone(CENTRAL)
    return f"{dateformat.format(local, layout)} {local.tzname()}"
