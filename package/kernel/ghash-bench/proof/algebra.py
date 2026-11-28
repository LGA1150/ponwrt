# SPDX-License-Identifier: GPL-2.0-only
"""Check the straight-line GHASH arithmetic and the loop invariant in the four-block routine."""

import re
from collections import namedtuple

# A register is a list of bits, least significant first. Each bit is a
# bitset of monomials over GF(2). Allocate distinct variables for Y, all
# four input blocks and all four powers, even though real powers are related.
D = 5 * 128
K = 4 * 128
PRODUCT = D + K
MASK64 = (1 << 64) - 1

Checkpoint = namedtuple('Checkpoint', 'regs live written offset')


def symbols(first, n=128):
    return [1 << i for i in range(first, first + n)]


def xor(a, b):
    assert len(a) == len(b)
    return [x ^ y for x, y in zip(a, b)]


def permute(a, indices, width):
    result = []
    for i in indices:
        # Out-of-range TBL indices select a zero byte.
        start = i * width
        result.extend(a[start:start + width] if start < len(a) else [0] * width)
    return result


def reverse(a):
    return permute(a, reversed(range(len(a) // 8)), 8)


def shift(a, n):
    if n < 0:
        return a[-n:] + [0] * (-n)
    return [0] * n + a[:len(a) - n]


def multiply_bit(a, b):
    # A single-block product may exchange the data and key lanes.
    if not a or not b:
        return 0
    if a >= 1 << D:
        a, b = b, a
    assert a < 1 << D and b < 1 << PRODUCT and b % (1 << D) == 0
    result = 0
    while a:
        i = (a & -a).bit_length() - 1
        # Shift K key bits from D to PRODUCT + i * K.
        result ^= b << (K * (i + 1))
        a &= a - 1
    return result


def pmull(a, b):
    assert len(a) == len(b) == 64
    result = [0] * 128
    for lane in range(8):
        for i in range(8):
            for j in range(8):
                result[16 * lane + i + j] ^= multiply_bit(a[8 * lane + i], b[8 * lane + j])
    return result


def expected(n):
    # Form the unreduced polynomial independently. Data word 0 is Y.
    # Y and X1 both multiply power n. Xn multiplies the first power.
    product = [0] * 256
    for word in range(n + 1):
        power = n - max(1, word)
        for i in range(128):
            base = PRODUCT + (128 * word + i) * K + 128 * power
            for j in range(128):
                product[i + j] ^= 1 << (base + j)

    # Divide by z^128 modulo z^128 + z^127 + z^126 + z^121 + 1.
    # Cancel each low coefficient with the corresponding multiple of P.
    for i in range(128):
        for degree in (121, 126, 127, 128):
            product[i + degree] ^= product[i]
    return product[128:]


def alu(op, args, r, mul):
    """Execute the data operations used by the little-endian routine."""
    regs = [s.split('.')[0] for s in args]
    dst, src = regs[:2]
    if op == 'fmov':
        if dst.startswith('d'):
            r['v' + dst[1:]] = r[src] + [0] * 64
        elif dst.startswith('v'):
            assert args[0].endswith('.d[1]')
            r[dst] = r[dst][:64] + r[src]
        elif src.startswith('d'):
            r[dst] = r['v' + src[1:]][:64]
        else:
            assert args[1].endswith('.d[1]')
            r[dst] = r[src][64:]
        return

    a = r[src]
    if op in ('eor', 'orr'):
        if dst.startswith('v'):
            assert all(arg.endswith('.16b') for arg in args)
        b = r[regs[2]]
        if len(args) == 4:
            direction, n = args[3].split(' #')
            if direction == 'ror':
                assert len(b) == 64 and int(n) == 32
                b = b[32:] + b[:32]
            else:
                b = shift(b, {'lsl': 1, 'lsr': -1}[direction] * int(n))
        if op == 'orr':
            assert all(not x or not y for x, y in zip(a, b))
        r[dst] = xor(a, b)
    elif op in ('and', 'bic'):
        mask = int(args[2][1:], 0)
        if op == 'bic':
            mask = ~mask
        r[dst] = [x if mask >> i & 1 else 0 for i, x in enumerate(a)]
    elif op == 'bfi':
        assert args[2:] == ['#32', '#32']
        r[dst] = r[dst][:32] + a[:32]
    elif op == 'lsr':
        r[dst] = shift(a, -int(args[2][1:]))
    elif op == 'rev':
        r[dst] = reverse(a)
    elif op in ('rev16', 'rev32', 'rev64'):
        widths = {('rev16', '16b'): 8, ('rev32', '8h'): 16, ('rev64', '4s'): 32}
        width = widths[op, args[0].split('.')[1]]
        r[dst] = permute(a, (j ^ 1 for j in range(128 // width)), width)
    elif op == 'shl':
        width = {'2d': 64, '4s': 32}[args[0].split('.')[1]]
        n = int(args[2][1:])
        r[dst] = sum((shift(a[i:i + width], n) for i in range(0, 128, width)), [])
    elif op == 'tbl':
        assert all(arg.endswith('.16b') for arg in args)
        r[dst] = permute(a, r[regs[2]], 8)
    elif op in ('pmull', 'pmull2'):
        assert args[0].endswith('.8h')
        assert all(x.endswith('.16b' if op == 'pmull2' else '.8b') for x in args[1:])
        p = 64 if op == 'pmull2' else 0
        r[dst] = mul(a[p:p + 64], r[regs[2]][p:p + 64])
    elif op in ('uzp1', 'uzp2', 'trn1', 'trn2'):
        width = {'4s': 32, '8h': 16}[args[0].split('.')[1]]
        n = 128 // width
        j = int(op.endswith('2'))
        if op.startswith('uzp'):
            indices = range(j, 2 * n, 2)
        else:
            indices = [i + t for i in range(j, n, 2) for t in (0, n)]
        r[dst] = permute(a + r[regs[2]], indices, width)
    elif op == 'zip1':
        assert args[0].endswith('.2d')
        r[dst] = a[:64] + r[regs[2]][:64]
    elif op == 'ext':
        assert args[3] in ('#4', '#8', '#12')
        start = 8 * int(args[3][1:])
        r[dst] = a[start:] + r[regs[2]][:start]
    elif op == 'dup':
        assert args[0].endswith('.2d')
        r[dst] = a + a
    else:
        raise ValueError((op, args))


class Registers(dict):
    """Record the inputs read before a write on each path from the backedge."""

    def checkpoint(self):
        self.live = set()
        self.written = set()

    def __getitem__(self, key):
        if key not in self.written:
            self.live.add(key)
        return super().__getitem__(key)

    def __setitem__(self, key, value):
        self.written.add(key)
        super().__setitem__(key, value)


def execute(program, y, data, mul):
    """Run one update. Keep the input pointer as a relative byte offset."""
    code, labels, masks = program
    powers = [symbols(D + i * 128) for i in range(4)]
    words = [reverse(x)[i:i + 64] for x in data for i in (0, 64)]
    saved = {f'x{i}': f'saved{i}' for i in range(19, 23)}
    r = Registers(x0=len(data), x3=0, **saved)
    r.checkpoint()
    states, reads = [], []
    pc = pos = 0
    stack = None
    result = y
    while True:
        line = code[pc]
        pc += 1
        op, _, operands = line.partition(' ')
        args = operands.replace('{', '').replace('}', '').split(', ')
        dst = args[0]
        if op == 'ret':
            assert stack is None and all(r[k] == v for k, v in saved.items())
            assert sorted(reads) == list(range(0, 16 * len(data), 8))
            return result, states
        if op in ('sub', 'subs', 'ands', 'tst'):
            a = r[args[-2]]
            b = int(args[-1][1:])
            if op in ('subs', 'sub'):
                r[dst] = (a - b) & MASK64
                if op == 'subs':
                    carry = a >= b
            else:
                zero = (a & b) == 0
                if op == 'ands':
                    r[dst] = a & b
        elif op.startswith('b.') or op in ('b', 'cbz', 'tbz'):
            if op == 'b.hs':
                r.checkpoint()
                # Snapshot register values now. The two sets record use
                # until the next backedge or return, whichever comes first.
                states.append(Checkpoint(dict(r), r.live, r.written, pos))
            if op == 'tbz':
                take = not (r[dst] & (1 << int(args[1][1:])))
            elif op == 'cbz':
                take = not r[dst]
            elif op in ('b.eq', 'b.ne'):
                take = zero == (op == 'b.eq')
            else:
                take = {'b': True, 'b.hs': carry, 'b.lo': not carry}[op]
            if take:
                pc = labels[args[-1]]
        elif line == 'stp x19, x20, [sp, #-32]!':
            assert stack is None
            stack = (r['x19'], r['x20'])
        elif line == 'stp x21, x22, [sp, #16]':
            assert stack is not None and len(stack) == 2
            stack += (r['x21'], r['x22'])
        elif line == 'adrp x4, .Lpmull_p8_4x_masks':
            r['x4'] = 'page'
        elif line == 'add x4, x4, :lo12:.Lpmull_p8_4x_masks':
            assert r['x4'] == 'page'
            r['x4'] = 'masks'
        elif op == 'ld2':
            assert args[1] == '[x3]'
            index = r['x3']
            a, b = powers[index:index + 2]
            lo, hi = args[0].split('-')
            assert lo.endswith('.2d') and hi.endswith('.2d')
            r[lo.split('.')[0]] = a[:64] + b[:64]
            r[hi.split('.')[0]] = a[64:] + b[64:]
            if len(args) == 3:
                assert args[2] == '#32'
                r['x3'] += 2
        elif line == 'ld1 {v16.16b}, [x3]':
            r['v16'] = powers[r['x3']]
        elif line == 'ldp q21, q22, [x4, #32]':
            assert r['x4'] == 'masks'
            r['v21'], r['v22'] = masks[2:]
        elif op == 'ldp':
            assert args[2:] == ['[x1]']
            r[dst], r[args[1]] = y[:64], y[64:]
        elif op == 'stp':
            assert args[2:] == ['[x1]']
            result = r[dst] + r[args[1]]
        elif op in ('ldr', 'ldur'):
            m = re.fullmatch(r'\w+, \[(\w+)(?:, #(-?\d+))?\](?:, #(\d+))?', operands)
            base, offset, advance = m.groups()
            offset = int(offset or 0)
            assert offset % 8 == 0
            assert not advance or base == 'x2' or line == 'ldr x19, [sp], #32'
            if base == 'x2':
                assert 0 <= pos + offset < len(data) * 16
                reads.append(pos + offset)
                r[dst] = words[(pos + offset) // 8]
                pos += int(advance or 0)
            elif base == 'x1':
                r[dst] = y[8 * offset:8 * offset + 64]
            elif base == 'sp':
                assert stack is not None and 0 <= offset < 32
                r[dst] = stack[offset // 8]
                if advance:
                    stack = None
            else:
                assert base == 'x4' and r[base] == 'masks' and offset % 16 == 0
                r['v' + dst[1:]] = masks[offset // 16]
        else:
            alu(op, args, r, mul)


def verify(program):
    # The only use of the remaining count in the repeating group is
    # subtracting four and testing for borrow. Its value cannot affect
    # data or addresses. The exit masks the underflowed count modulo 4.
    code, labels, _ = program
    # Digest and input base addresses stay fixed, except for the
    # post-indexed input loads tracked as pos in execute().
    assert not any(re.match(r'\w+ x[12],', s) for s in code)
    assert not any(re.search(r'\bx(?:18|2[3-9]|30)\b', s) for s in code)
    count_ops = [s for s in code if re.search(r'\bx0\b', s)]
    assert count_ops == [
        'subs x5, x0, #3', 'sub x0, x0, #4', 'subs x0, x0, #4',
        'ands x0, x0, #3', 'cbz x0, .Ldone', 'tbz x0, #1, .Ltiny1',
        'tbz x0, #1, .Lone', 'sub x0, x0, #3',
    ]
    assert labels['.Lfour_loop'] < labels['.Lpaired'] < code.index('subs x0, x0, #4')
    y = symbols(0)
    data = [symbols(128 * i) for i in range(1, 5)]
    for n in range(5):
        got, _ = execute(program, y, data[:n], pmull)
        assert got == (expected(n) if n else y), f'{n}-block arithmetic'
    print('PASS zero-length identity and all coefficients for 1 to 4 blocks')

    # Give each distinct PMULL input pair fresh output bits. Equality in
    # this model holds for any deterministic multiply, even across groups.
    products = {}

    def opaque(a, b):
        key = (tuple(a), tuple(b))
        if key not in products:
            products[key] = symbols(PRODUCT + 512 + 128 * len(products))
        return products[key]

    extra = [symbols(PRODUCT + i * 128) for i in range(4)]
    # Include registers used only during the last reduction or short tail.
    first, _ = execute(program, y, data, opaque)
    live = set()
    for tail in range(3):
        separate, _ = execute(program, first, extra[:tail], opaque)
        together, states = execute(program, y, data + extra[:tail], opaque)
        assert separate == together, f'{tail}-block tail'
        live.update(states[0].live)
    print('PASS one- and two-block tails')

    # At the branch, a new standalone four-block group must agree with
    # one started while the previous group was still being reduced.
    for n in (3, 4):
        first, _ = execute(program, y, data[:n], opaque)
        separate, (fresh,) = execute(program, first, extra, opaque)
        together, (prev, joined) = execute(program, y, data[:n] + extra, opaque)
        assert together == separate
        assert prev.offset == n * 16 and joined.offset - prev.offset == fresh.offset == 64
        changed = {reg for reg in fresh.regs.keys() | joined.regs.keys()
                   if fresh.regs.get(reg) != joined.regs.get(reg)}
        used = live | prev.live
        assert changed.isdisjoint(used), changed & used
        assert changed <= prev.written, changed - prev.written
        print(f'PASS {n} + 4 blocks, {len(used)} live registers')
