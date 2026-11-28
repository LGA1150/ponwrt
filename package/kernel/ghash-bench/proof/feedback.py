# SPDX-License-Identifier: GPL-2.0-only
"""Derive a necessary delay between an export and the next dependent input."""

import re

# Transfer names for one group, in issue order starting at cycle 58.
# A,B,I,M label arithmetic rows. A,B,C after the dot label their input
# columns. For example B.Ch is the high lane of B's halfword sums.
MOVES = """
A.A A.B A.Ah A.Bh A.C A.Ch B.A A.rp0 B.Ah A.rp1 B.B A.rq0 A.rq1 B.C
B.Bh B.Ch I.A B.rp0 I.Ah B.rp1 I.B B.rq0 B.rq1 I.C I.Bh I.Ch M.A I.rp1
M.Ah I.rp0 M.B I.rq1 I.rq0 M.C M.Bh M.Ch M.rp0 M.rp1 Z.Z M.rq0 Z.Zh
M.rq1 Z.rv0 Z.rv1 Z.rw0 Z.rw1 Z.ru0 Z.ru1
""".split()


def distances(loop, times):
    body = list(zip(times, loop))
    body.sort(key=lambda pair: (pair[0] - 58) % 156)
    # Map each integer register to its producer and the longest path
    # from each of the preceding group's exports. Loads are always ready.
    regs = {}
    paths = {}
    visited = set()
    for group in (-1, 0):
        names = iter(MOVES)
        for cycle, line in body:
            op, args = line.split(' ', 1)
            if op in ('b.hs', 'subs') or (op != 'fmov' and not args.startswith('x')):
                continue
            xs = re.findall(r'\bx\d+', args)
            if op == 'fmov':
                name = next(names)
                assert ('.r' in name) == args.startswith('x') and len(xs) == 1
                if '.r' in name:
                    if group == -1:
                        visited.add(name)
                    regs[xs[0]] = op, {(group, name): 0}
                elif group == 0:
                    paths[name] = {k: d + 1 for k, d in regs[xs[0]][1].items()}
                continue
            dst, *inputs = xs
            if op == 'bfi':
                inputs.insert(0, dst)
            if op == 'ldr':
                inputs = []
            if cycle in (137, 140):
                # B uses H. Relax the scalar join to a free pre-join
                # so that the bound also applies when B uses P. Other
                # rows that switch to H can only add dependencies.
                assert op == 'eor' and inputs[0] in regs
                assert all('.rq' in name for _, name in regs[inputs[0]][1])
                regs[dst] = regs[inputs[0]]
                continue
            ready = {}
            for i, src in enumerate(inputs):
                prev, starts = regs.get(src, (None, {}))
                shift = op == 'bfi' or (i == 1 and ', ' in args and
                                         any(s in args for s in ('lsl ', 'lsr ', 'ror ')))
                delay = 1 + shift + (prev == 'fmov')
                for key, distance in starts.items():
                    ready[key] = max(ready.get(key, 0), distance + delay)
            regs[dst] = op, ready
        assert next(names, None) is None

    dependent = {'A.Bh', 'A.Ch', 'B.Bh', 'B.Ch', 'M.Bh', 'M.Ch',
                 'I.B', 'I.Bh', 'I.C', 'I.Ch', 'Z.Zh'}
    assert len(visited) == 22 and len(paths) == 26
    assert {k for k, v in paths.items() if v} == dependent
    assert all(set(d) == {(-1, k) for k in visited} for d in paths.values() if d)
    smallest = min(v for d in paths.values() for v in d.values())
    assert smallest == 7
    print('PASS 22 exports to 11 dependent inputs, minimum distance 7 cycles')
    return smallest
