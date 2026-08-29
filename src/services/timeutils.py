"""Time formatting helpers."""


def format_hms(seconds):
    """Format a duration in seconds as ``HH:MM:SS`` (zero-padded).

    Reproduces exactly the arithmetic that was duplicated across the contest
    views: the value is truncated to an int, then split with integer floor
    division and Python modulo. Negative inputs therefore render with a leading
    '-' on the hours field (callers that want a floor at zero check for that),
    matching the previous inline behavior.
    """
    seconds = int(seconds)
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_ms(seconds):
    """Format a short duration as ``M:SS.cc`` (hundredths of a second).

    For speed formats, where whole seconds are too coarse to separate a field:
    a ten-minute blitz with a hundred entrants collides constantly at second
    resolution. Negative inputs clamp to zero rather than rendering a sign,
    because a finish time before the start is a clock artefact, not a result.
    """
    seconds = max(0.0, float(seconds))
    minutes = int(seconds // 60)
    rest = seconds - minutes * 60
    return f"{minutes}:{rest:05.2f}"
