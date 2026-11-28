# SPDX-License-Identifier: GPL-2.0-only
"""Lower bound for one split row with a shared pool of SIMD temporaries."""

from functools import lru_cache
from math import inf


# Each column is a two-lane input. Each lane has an ordinary byte product
# and a product using a byte-swapped key. Store completion in a 6-bit mask.
LO, HI, D0, W0, D1, W1 = [1 << i for i in range(6)]
DONE = LO | HI | D0 | W0 | D1 | W1
SWAPPED = W0 | W1


def live(a, b, d, w):
    # A register can be overwritten by its last use. D and W include
    # individual products as well as partial XORs, one register each.
    return (0 < a < DONE) + (0 < b < DONE) + d + w


def pressure(cap, *, delay=True):
    """Minimize forced unused half-lanes through the last of eight PMULLs.

    Ignore the third column, all scalar dependencies, key availability,
    and even the second cycle of FMOV-to-multiply latency. Only retain
    the inability to XOR a multiply result in the very next cycle.
    """
    @lru_cache(None)
    def visit(a, b, d, w, shifts, recent):
        used = live(a, b, d, w)
        if used > cap:
            return inf
        if a == b == DONE:
            return 0

        # Cost only a cycle that starts AND ends with this one row
        # occupying every temporary. Other rows are free at all other times.
        best = inf

        def issue(x, y, diag, rev, joined=shifts, last=None, unused=0):
            nonlocal best
            charge = unused if used == cap == live(x, y, diag, rev) else 0
            best = min(best, charge + visit(x, y, diag, rev, joined, last))

        # Either half of an input can be installed while the other column
        # progresses. FMOV D clears the upper part, so it must come first.
        ma = LO if not a else (HI if not a & HI else 0)
        mb = LO if not b else (HI if not b & HI else 0)
        if ma:
            issue(a | ma, b, d, w, unused=1)
        if mb:
            issue(a, b | mb, d, w, unused=1)
        if ma and mb:
            issue(a | ma, b | mb, d, w)

        for index, col in enumerate((a, b)):
            for lane, op in ((LO, D0), (LO, W0), (HI, D1), (HI, W1)):
                if col & lane and not col & op:
                    swap = bool(op & SWAPPED)
                    x, y = (a | op, b) if index == 0 else (a, b | op)
                    issue(x, y, d + (not swap), w + swap,
                          last=('W' if swap else 'D') if delay else None)

        # All ready members of a sum are interchangeable. Permit any
        # binary XOR tree, including folds before all terms have arrived.
        if d - (recent == 'D') >= 2:
            issue(a, b, d - 1, w)
        if w - (recent == 'W') >= 2:
            issue(a, b, d, w - 1)

        # If W completes early, allow either SHL or TBL immediately.
        # Their outputs belong to D. Only the second use releases W.
        if a & b & SWAPPED == SWAPPED and w == 1:
            assert shifts in (0, 1)
            issue(a, b, d + 1, 1 - shifts, shifts + 1)

        # One wait clears the only latency retained in this relaxation.
        # An additional wait would repeat the same state at no lower cost.
        if recent is not None:
            issue(a, b, d, w, unused=2)
        return best

    return visit(0, 0, 0, 0, 0, None)
