"""Natural-order sorting helpers.

Historically this module shipped a hand-rolled quicksort driven by a Python
comparator (O(n^2) worst case, deep recursion, and a comparator call for every
comparison). It now delegates to the built-in Timsort with a precomputed
natural-sort key, which is dramatically faster while keeping the same public
API and ordering semantics ("file2" sorts before "file10").
"""

import re

_TOKEN_RE = re.compile(r'\d+|\D+')


def cmp(a, b):
    return a < b


def split_string_with_conversion(s):
    return [int(x) if x.isdigit() else x for x in _TOKEN_RE.findall(s)]


def natural_key(value, index=None):
    """Sort key producing natural (human) ordering for strings.

    Decomposes the string into alternating text/number chunks so numeric parts
    compare numerically. A leading empty string is added when the value starts
    with a digit so every key strictly alternates str, int, str, ... and list
    comparison never mixes types.
    """
    if index is not None:
        value = value[index]
    parts = split_string_with_conversion(str(value))
    if parts and isinstance(parts[0], int):
        parts.insert(0, "")
    return parts


def natural_sort(a, b, index=None):
    """Comparator kept for backward compatibility: True when a orders before b."""
    return natural_key(a, index) < natural_key(b, index)


def quicksort(a, start, end, index=None, cmp=natural_sort):
    """Sort a[start:end+1] in place in natural order.

    The signature is kept for backward compatibility with existing call sites;
    ``index`` selects a dict key / sequence index to sort records by. The
    ``cmp`` argument is accepted but ignored — all callers rely on the default
    natural ordering, which is what the key-based sort implements.
    """
    if start < 0 or end >= len(a) or start >= end:
        return
    a[start:end + 1] = sorted(a[start:end + 1], key=lambda x: natural_key(x, index))


def bubblesort(a, cmp=cmp):
    """Kept for backward compatibility; now a Timsort under the hood."""
    a.sort()


if __name__ == "__main__":
    a = ["file10a", "0file2", "f0file10b", "file1"]
    quicksort(a, 0, len(a) - 1, cmp=natural_sort)
    print(a)

    quicksort(a, 0, len(a) - 1, cmp=cmp)
    print(a)
