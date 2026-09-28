"""One entrant's personal contest window.

A windowed contest gives each entrant their own clock: it starts when they first
open the contest and runs for ``contests.window_time_seconds``. Three separate
places used to work that out by hand, from different anchors, and they disagreed
with each other -- on a ten minute window a contestant could submit for 10
minutes, browse the landing page for 20, and read the full paper on
``/preview`` forever, because that route never checked at all. This module is
the single answer to "where is this person in their window?".

Anchoring on the start
----------------------
``contest_users.end_time`` records when a window closes, which is the wrong
thing to persist: every question anyone actually asks ("how long have they had
it open?", "how fast did they finish?") has to reconstruct the start by
subtracting the *current* configured duration. That makes elapsed time a
double subtraction -- which is where ``10:00.14`` finish times came from -- and
it silently rewrites history for everyone already underway if an organiser
edits ``window_time_seconds`` mid-contest.

``started_at`` is the durable fact, so that is what we prefer, at millisecond
resolution. ``end_time`` is still written for older code paths and older rows,
and a row that only has ``end_time`` falls back to ``end_time - duration``,
which is exactly the previous behaviour.

Grace
-----
``submittable`` stays true for a few seconds past the close. A client that
auto-submits on the stroke of the deadline still has to get the request across
the network, and rejecting it would throw away everything the contestant typed
over a latency spike. The finish time is clamped to the window regardless, so
the grace cannot buy anyone a better placing -- it only avoids losing work.
"""

from datetime import datetime, timedelta, timezone

# How long after the close a finalize already in flight is still accepted.
GRACE_SECONDS = 10

_SECONDS = "%Y-%m-%d %H:%M:%S"
_MILLIS = "%Y-%m-%d %H:%M:%S.%f"


def parse(stamp):
    """Read a stored timestamp, with or without a fractional part."""
    if not stamp:
        return None
    if isinstance(stamp, datetime):
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    for fmt in (_MILLIS, _SECONDS):
        try:
            return datetime.strptime(str(stamp), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


class WindowState:
    """Where one entrant stands in their window. All times are UTC."""

    __slots__ = ("enabled", "duration", "started_at", "ends_at",
                 "elapsed", "remaining", "expired", "submittable")

    def __init__(self, enabled, duration, started_at, ends_at,
                 elapsed, remaining, expired, submittable):
        self.enabled = enabled
        self.duration = duration
        self.started_at = started_at
        self.ends_at = ends_at
        self.elapsed = elapsed
        self.remaining = remaining
        self.expired = expired
        self.submittable = submittable

    def __repr__(self):  # pragma: no cover - debugging aid
        if not self.enabled:
            return "<WindowState disabled>"
        return ("<WindowState elapsed=%.2f remaining=%.2f expired=%s>"
                % (self.elapsed, self.remaining, self.expired))


_OPEN = WindowState(False, 0, None, None, 0.0, 0.0, False, True)


def state(contest, entry, now=None):
    """Resolve the window for ``entry`` in ``contest``.

    ``contest`` needs ``use_window_timer`` and ``window_time_seconds``; ``entry``
    is the ``contest_users`` row, or ``None`` when they have not entered yet.
    A contest without a window, or an entrant who has not started one, is never
    expired and always submittable -- callers can use this unconditionally.
    """
    if not contest or not contest.get("use_window_timer"):
        return _OPEN
    try:
        duration = float(contest.get("window_time_seconds") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        return _OPEN

    started = ends = None
    if entry:
        started = parse(entry.get("started_at"))
        if started is None:
            # Legacy row: only the close was recorded. Reconstruct the start
            # from the duration, which is what every call site used to do.
            ends = parse(entry.get("end_time"))
            if ends is not None:
                started = ends - timedelta(seconds=duration)
    if started is None:
        # Entered but unclocked, or not entered at all: nothing to enforce yet.
        return WindowState(True, duration, None, None, 0.0, duration, False, True)

    if ends is None:
        ends = started + timedelta(seconds=duration)
    now = now or datetime.now(timezone.utc)
    elapsed = (now - started).total_seconds()
    return WindowState(
        enabled=True,
        duration=duration,
        started_at=started,
        ends_at=ends,
        # Clamped so a caller can render these directly.
        elapsed=min(max(elapsed, 0.0), duration),
        remaining=min(max((ends - now).total_seconds(), 0.0), duration),
        expired=now >= ends,
        submittable=now < ends + timedelta(seconds=GRACE_SECONDS),
    )


def finish_elapsed(contest, entry, finished_at):
    """Seconds from window start to ``finished_at``, clamped to the window.

    The scoreboard's speed ranking. Clamping matters: ``end_time`` is stored to
    the second while a finish stamp carries milliseconds, so the naive
    subtraction can land just past the cap and print ``10:00.14`` on a ten
    minute contest. Returns ``None`` when there is no window or no finish.
    """
    win = state(contest, entry, now=finished_at)
    if not win.enabled or win.started_at is None or finished_at is None:
        return None
    elapsed = (finished_at - win.started_at).total_seconds()
    return min(max(elapsed, 0.0), win.duration)
