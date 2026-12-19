# SPDX-License-Identifier: GPL-2.0-only
"""Enumerate the explicitly priced four-block layouts in families.md."""

from collections import Counter
from itertools import product
from math import inf
from pathlib import Path

from pressure import pressure

# Full-width SIMD, transfers, scalar instructions, byte multiplies (part of Q).
DIRECT = {'D': (31, 10, 14, 16), 'E': (35, 8, 8, 16),
          'O': (35, 8, 6, 16), 'V': (39, 6, 0, 16)}
SPLIT = {'H': (28, 10, 8, 12), 'P': (29, 10, 6, 12), 'C': (33, 8, 0, 12)}
ROWS = DIRECT | SPLIT
NINTH = {'D': (14, 8, 10, 8), 'E': (18, 6, 6, 8),
         'O': (18, 6, 5, 8), 'V': (22, 4, 1, 8)}
# Three extra scalar instructions for packing the sums are charged here.
NINTH_SPLIT = {'Y': (16, 7, 9, 6), 'J': (17, 7, 8, 6), 'T': (21, 5, 4, 6)}
LAST = NINTH | NINTH_SPLIT


def bound(q, f, g):
    return max((q + f + g + 1) // 2, q + (f + 1) // 2)


def cost(rows, z, reserve, crossing):
    """Return Q,F,G,PMULL including the minimum permutation remakes."""
    a, b, i, m = (row in SPLIT for row in rows)
    prep = 10 * (a + b) + (6 if a and b else 10) * i + (2 if a and b else 10) * m
    shared = 72 - 2 * sum(crossing)
    keys = 27 + (z in NINTH_SPLIT)
    masks = int(z in NINTH or not all((a, b, i, m)))
    masks += z in NINTH_SPLIT or any((a, b, i, m))
    masks += ('C' in rows or z in 'EVT') + (z in 'OV')
    remakes = max(0, keys + masks + reserve - 32)
    q, f, g, mul = map(sum, zip(*(ROWS[row] for row in rows), LAST[z]))
    return q + remakes, f, g + shared + prep, mul


def half_cycles(rows, z, reserve, crossing, gaps, control=2):
    q, f, g, _ = cost(rows, z, reserve, crossing)
    simple = max(q + f + g - 2 + control, 2 * q + f)
    split = sum(row in SPLIT for row in rows)
    if not split or reserve >= 5:
        return simple
    if reserve <= 3:
        assert gaps[3] == inf
        return inf
    # Do not bill a permutation twice. Even if every remake fits in the
    # gaps, the other operations and the unavoidable gaps remain.
    base = cost(rows, z, 0, crossing)[0]
    return max(simple, 2 * base + f + split * gaps[4])


def path(lanes):
    """Minimum cycles ignoring dependencies, without crossing the ends."""
    i = cycles = 0
    while i < len(lanes):
        if i + 1 < len(lanes) and lanes[i] + lanes[i + 1] <= 2:
            i += 1
        i += 1
        cycles += 1
    return cycles


def ordered_bound(order):
    lanes = [{'Q': 2, 'F': 1, 'G': 0}[op] for op in order]
    none = path(lanes)
    if lanes[-1] + lanes[0] > 2:
        return none
    # Two boundary states (paired or unpaired) give three simple cycles.
    every = 1 + path(lanes[1:-1])
    alternating = (1 + path(lanes[1:]) + path(lanes[:-1])) / 2
    return min(none, every, alternating)


def verify(witness):
    gaps = {r: pressure(r) for r in (3, 4, 5)}
    assert gaps == {3: inf, 4: 3, 5: 0}
    assert pressure(4, delay=False) == 0
    print('PASS split row, 3 registers impossible, 4 lose >=3 half-lanes, 5 lose >=0')

    full = (1, 1)
    assert cost('PPPP', 'D', 5, (0, 0)) == (132, 48, 134, 56)
    assert cost('PHPP', 'D', 5, full) == witness == (131, 48, 132, 56)
    assert half_cycles('PHPP', 'D', 5, full, gaps) == 311

    # A fixed layout repeated once per loop. Two issue slots and two
    # SIMD lanes are independent limits. Charge the larger of the two.
    one_h = {('P' * i + 'H' + 'P' * (3 - i), 'D', full) for i in range(4)}
    expected = {
        # r:  raw, straight, one crossing, both, split Z, 2 groups
        3: (154, 162, 162, 162, 165, 324),
        4: (155, 158, 157, 157, 158, 312),
        5: (156, 157, 156, 156, 156, 310),
        6: (156, 158, 157, 156, 157, 312),
        7: (157, 158, 158, 157, 158, 313),
    }
    for r in expected:
        raw, floors, twice = {}, {}, {}
        for rs in product(ROWS, repeat=4):
            rows = ''.join(rs)
            for z, pack in product(LAST, product((0, 1), repeat=2)):
                key = rows, z, pack
                q, f, g, _ = cost(rows, z, r, pack)
                raw[key] = bound(q, f, g)
                half = half_cycles(rows, z, r, pack, gaps)
                floors[key] = (half + 1) // 2 if half != inf else inf
                # Two copies of this recipe share one SUBS and one branch.
                # Do not round up the time per group before doubling it.
                twice[key] = half_cycles(rows, z, r, pack, gaps, control=1)

        assert len(raw) == 7**5 * 4 == 67228
        per_pack = [min(v for k, v in floors.items() if sum(k[2]) == i)
                    for i in range(3)]
        split_z = min(v for k, v in floors.items() if k[1] in NINTH_SPLIT)
        stats = (min(raw.values()), *per_pack, split_z, min(twice.values()))
        print('r=%d  raw=%d  crossings=0/1/2 %d/%d/%d  split-Z=%d  double=%d'
              % (r, *stats))
        if r == 4:
            close = {k for k, v in raw.items() if v < 156}
            assert close == one_h | {('PPPP', 'D', full)}
            assert {floors[k] for k in close} == {159, 160}
        if r == 5:
            assert [sum(v == 156 and sum(k[2]) == n for k, v in floors.items())
                    for n in range(3)] == [0, 2, 18]
            assert {k for k, v in twice.items() if v == 310} == one_h
        assert stats == expected[r], (r, stats)
    # With no paired split the minimum stays >=162 even with free remakes.
    assert min(bound(*cost(rows, z, 0, full)[:3])
               for rows in product(DIRECT, repeat=4) for z in LAST) >= 162
    print('PASS 67,228 layouts per register budget, minimum 156 cycles per 64 B')
    # Fold groups of four corresponding product vectors with three XORs.
    multiplies = (4 * 16**2 // 8, 4 * 3 * 8**2 // 8)
    assert [n + 3 * (n // 4) for n in multiplies] == [224, 168]
    print('PASS schoolbook and one-split lane folding, bounds 224 and 168 cycles')

    orders = Path(__file__).with_name('orders.txt').read_text().splitlines()
    assert len(orders) == 30
    close = {}
    for line in orders:
        name, order = line.split()
        counts = Counter(order)
        floor = bound(counts['Q'], counts['F'], counts['G'])
        ordered = ordered_bound(order)
        assert ordered >= 158, (name, ordered)
        if floor < 158:
            close[name] = (floor, ordered)
    assert close == {'alt48': (157, 158), 'mix48': (157, 158), 'tr48': (157, 159)}
    print('PASS 30 fixed instruction orders, including recursive Karatsuba')
