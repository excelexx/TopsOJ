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
