# SPDX-License-Identifier: GPL-2.0-only
"""Verify packed SIMD witnesses for a relaxation that omits scalar work."""

from collections import Counter
from itertools import combinations
from pathlib import Path


def placements():
    """Group two missing keys under P row and diagonal-column exchange."""
    slots = [(i, k) for i, cols in enumerate(('ABC',) * 3 + ('AB', 'C', 'AB'))
             for k in cols]
    counts = Counter()
    for keys in combinations(slots, 2):
        rows = ['P', 'P', 'P', 'H', 'T', 'Z']
        for i, k in keys:
            rows[i] += k
        # Only split columns A and B are symmetric, never the Z keys.
        for i in range(4):
            if 'A' not in rows[i]:
                rows[i] = rows[i].replace('B', 'A')
        counts[tuple(sorted(rows[:3], reverse=True) + rows[3:])] += 1
    return counts


class Recipe:
    def __init__(self, row):
        self.ops = {}
        self.folds = {}
        self.missing = row[1:]
        kind = row[0]
        if kind == 'Z':
            x = self.input('Z')
            u = self.fold('U', self.mul('a', x))
            v = self.fold('V', self.mul('b', x, self.key('A')))
            r = self.op('R', 'tbl', x[1])
            w = self.fold('W', self.mul('c', x, self.key('B', 'tbl'))
                          + self.mul('r', [r, r]))
            self.export('ru', u)
            self.export('rv', v)
            self.export('rw', w)
            return
        # H and T are the two independent halves of one scalar-join row.
        if kind in ('P', 'H'):
            a, u = self.column('A')
            b, v = self.column('B')
            w = self.fold('W', u + v)
            p = self.fold('P', a + b + self.correct('P', w))
            self.export('rp', p)
        if kind in ('P', 'T'):
            c, t = self.column('C')
            q = self.fold('Q', c + self.correct('Q', self.fold('V', t)))
            if kind == 'P':
                q = self.op('pre', 'xor', p, q)
            self.export('rq', q)

    def op(self, name, kind, *args):
        assert name not in self.ops
        self.ops[name] = kind, args
        return name

    def fold(self, name, terms):
        # The trace fixes the XOR cycles. Any two ready terms can be
        # consumed, so choose the oldest ones deterministically.
        nodes = [self.op(name + str(i), 'xor') for i in range(len(terms) - 1)]
        pool = set(terms)
        for n in nodes:
            self.folds[n] = pool
        return nodes[-1]

    def export(self, name, arg):
        for i in '01':
            self.op(name + i, 'out', arg)

    def key(self, name, kind='rev'):
        return (self.op('k' + name, kind),) if name in self.missing else ()

    def input(self, name):
        return [self.op(name, 'in'), self.op(name + 'h', 'hi', name)]

    def mul(self, name, x, key=()):
        return [self.op(name + str(i), 'mul', src, *key) for i, src in enumerate(x)]

    def correct(self, name, x):
        return [self.op(name + 's', 'shl', x), self.op(name + 't', 'tbl', x)]

    def column(self, name):
        x = self.input(name)
        return self.mul('d' + name, x), self.mul('w' + name, x, self.key(name))


def validate(rows, trace):
    graphs = list(map(Recipe, rows))
    times = {}
    for cycle, pair in enumerate(trace):
        for node in pair:
            assert node not in times
            times[node] = cycle
    ops = {(i, n): kind for i, g in enumerate(graphs)
           for n, (kind, _) in g.ops.items()}
    assert times.keys() == ops.keys()
    assert len(ops) == 131 + 48 and Counter(ops.values())['mul'] == 56
    moves = ('in', 'hi', 'out')
    assert sum(k in moves for k in ops.values()) == 48
    assert len(trace) == 155
    for pair in trace:
        assert sum(1 if ops[n] in moves else 2 for n in pair) == 2

    # Lifetime includes both halves of a packed input. At the last read
    # its register can become a result in the very same cycle.
    last = {}
    for (i, n), cycle in times.items():
        graph = graphs[i]
        kind, args = graph.ops[n]
        if n in graph.folds:
            pool = graph.folds[n]
            args = sorted(pool, key=lambda a: (times[i, a], a))[:2]
            assert len(args) == 2
            pool.difference_update(args)
            pool.add(n)
        if kind not in ('hi', 'out'):
            last[i, n] = cycle
        for a in args:
            src = (i, a)
            # An upper-lane FMOV preserves the low lane but updates the
            # register's issue time for a subsequent low-lane multiply.
            if ops[src] == 'in' and kind == 'mul' and times[i, a+'h'] < cycle:
                src = (i, a+'h')
            delay = 3 if ops[src] == 'mul' else 2
            delay -= kind in ('xor', 'out', 'hi')
            assert cycle >= times[src] + delay, (cycle, n, src)
            reg = (i, a[:-1]) if ops[i, a] == 'hi' else (i, a)
            last[reg] = cycle
    for g in graphs:
        assert all(len(pool) == 1 for pool in g.folds.values())
    live = [sum(times[n] <= t < end for n, end in last.items()) for t in range(155)]
    assert max(live) == 5 and live[-1] == 0
    return times


def traces():
    text = Path(__file__).with_name('vector-traces.txt').read_text()
    for group in text.strip().split('\n\n'):
        header, body = group.split('\n', 1)
        marker, *rows = header.split()
        assert marker == '#'
        trace = []
        for cycle in body.split():
            tokens = cycle.split('+')
            assert all(s[1] == ':' for s in tokens)
            trace.append([(int(s[0]), s[2:]) for s in tokens])
        yield tuple(rows), trace


def verify():
    counts = placements()
    assert len(counts) == 20 and sum(counts.values()) == 91
    good = set()
    for rows, trace in traces():
        assert rows in counts and rows not in good
        validate(rows, trace)
        good.add(rows)
    total = sum(counts[r] for r in good)
    print(f'PASS SIMD relaxation, 155 cycles with five registers for {len(good)} '
          f'classes covering {total} key placements')
    assert len(good) == 11 and total == 42


def describe(name):
    """Encode a recipe's dependencies and register uses for prefix.cpp."""
    g = Recipe(name)
    bit = {n: 1 << i for i, n in enumerate(g.ops)}
    def mask(names):
        return sum(bit[n] for n in names)

    assert len(bit) < 64
    moves = mask(n for n, (k, _) in g.ops.items() if k in ('in', 'hi', 'out'))
    mul = mask(n for n, (k, _) in g.ops.items() if k == 'mul')
    diag = mask(set(bit) & {'A', 'Ah', 'B', 'Bh'})
    sums = mask(set(bit) & {'C', 'Ch', 'Z', 'Zh'})
    folds = Counter()
    users = Counter()
    records = []
    for n, (kind, args) in g.ops.items():
        if n in g.folds:
            folds[mask(g.folds[n])] |= bit[n]
            continue
        need = mask(args)
        early = 0 if kind in ('xor', 'out', 'hi') else need
        for a in args:
            assert g.ops[a][0] != 'mul'  # all multiply users are in folds
            if kind == 'mul' and g.ops[a][0] == 'in':
                # A low multiply may precede the high write. If it
                # follows that write, the whole register must be ready.
                a += 'h'
                early |= bit[a]
            users[a] |= bit[n]
        records.append((n, need, early))
    yield name, len(records), len(folds), moves, mul, diag, sums
    for n, need, early in records:
        yield bit[n], need, early, users[n]
    yield from folds.items()


def prefixes(delay):
    """Check all 20 classes in the empty-at-boundary subfamily."""
    import os
    import subprocess
    import tempfile

    root = Path(__file__).resolve().parent
    lines = []
    for row in sorted({x for combo in placements() for x in combo}):
        lines.extend(describe(row))
    lines.append(('-',))
    lines.append((0, 13, 'P', 'P', 'P', 'HA', 'T', 'ZA'))
    lines.extend((delay, 13, *rows) for rows in placements())
    graph = ''.join(' '.join(map(str, line)) + '\n' for line in lines)
    with tempfile.TemporaryDirectory() as folder:
        binary = Path(folder) / 'prefix'
        subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-O3', '-Wall',
                        '-Wextra', '-Werror', root / 'prefix.cpp', '-o', binary], check=True)
        result = subprocess.check_output([binary], text=True, input=graph)
    control, *lengths = map(int, result.splitlines())
    assert control == 13 and len(lengths) == 20
    hist = Counter()
    for length, n in zip(lengths, placements().values()):
        hist[length] += n
    assert hist == {5: 15, 11: 52, 12: 24} and delay == 6
    print('PASS empty SIMD boundary, 91 placements, full-speed prefix lengths',
          sorted(hist.items()))


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Run without -O or PYTHONOPTIMIZE to enable checks')
    verify()
