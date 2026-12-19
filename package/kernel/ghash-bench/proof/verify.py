#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check the GHASH arithmetic and the fixed A53 loop schedule in patch 910."""

import argparse
import hashlib
import os
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

import algebra
import families
import feedback
import vector

PATCH = (Path(__file__).resolve().parents[4] / 'target/linux/generic/pending-6.18'
         / '910-crypto-arm64-ghash-aggregate-four-blocks.patch')
SYMBOL = 'pmull_ghash_update_p8_4x'
MEASURED = 'a136c0d6055d7e06850e6b39fd2b3d7f841eb065cf9b68d46daa341dfe2317fe'


def read_patch(path):
    """Extract the entire added function and its four permutation masks."""
    asm = '\n'.join(line[1:] for line in path.read_text().splitlines()
                    if line.startswith('+'))
    asm = re.sub(r'/\*.*?\*/', '', asm, flags=re.S)
    body = asm.split(f'SYM_FUNC_START({SYMBOL})')[1].split(f'SYM_FUNC_END({SYMBOL})')[0]
    code, labels = [], {}
    for line in body.splitlines():
        line = ' '.join(line.split())
        if line.endswith(':'):
            assert line[:-1] not in labels
            labels[line[:-1]] = len(code)
        elif line and line != '.align 4':
            code.append(line)

    table = asm.split('.Lpmull_p8_4x_masks:')[1].split('.popsection')[0]
    masks = []
    for line in table.splitlines():
        if line.strip():
            directive, values = line.split(None, 1)
            assert directive == '.byte'
            mask = bytes(map(int, values.split(',')))
            assert len(mask) == 16
            masks.append(mask)
    assert len(masks) == 4
    return code, labels, masks


def kind(line):
    op, operands = line.split(' ', 1)
    if op == 'fmov':
        return 'move'
    if re.match(r'v\d+\.(16b|8h|4s|2d),', operands):
        assert op in ('pmull', 'pmull2', 'eor', 'tbl', 'rev16', 'rev32', 'shl')
        return 'wide'
    assert op in ('and', 'bfi', 'bic', 'eor', 'ldr', 'ldur', 'lsr', 'orr',
                  'rev', 'subs', 'b.hs')
    assert operands.startswith('x') or op == 'b.hs'
    return 'scalar'


def spacing(reg, producer, consumer, shifted):
    """Minimum issue distance for the operand forms in this loop."""
    if reg.startswith('v'):
        latency = 3 if producer in ('pmull', 'pmull2') else 2
        return latency - (consumer in ('eor', 'fmov'))
    if consumer == 'fmov':
        return 1
    if producer in ('ldr', 'ldur'):
        return 3
    return 1 + shifted + (producer == 'fmov')


def schedule(loop):
    assert len(loop) == 311 and all('[sp' not in s for s in loop)
    # Cycle 153 issues a single wide instruction. All other cycles issue two.
    padded = loop.copy()
    padded.insert(2 * 153 + 1, '')
    slots = [[a, b] if b else [a] for a, b in zip(padded[::2], padded[1::2])]
    assert kind(slots[153][0]) == 'wide'
    assert sum(s.startswith('ldr x') for s in loop) == 8
    assert sum(s.startswith('pmull ') for s in loop) == 28
    assert sum(s.startswith('pmull2 ') for s in loop) == 28
    assert sum(s.endswith('ror #32') for s in loop) == 2
    pairs = Counter(tuple(map(kind, pair)) for pair in slots)
    assert pairs == {('wide', 'scalar'): 130, ('move', 'move'): 23,
                     ('move', 'scalar'): 2, ('wide',): 1}, pairs
    for pair in slots:
        if len(pair) == 1:
            continue
        a, b = pair
        if kind(a) == 'move' and kind(b) == 'scalar':
            assert re.fullmatch(r'fmov v\d+\.d\[1\], x\d+', a)
    times = [c for c, pair in enumerate(slots) for _ in pair]
    return times, slots


def check_schedule(loop, times):
    # Five vector temporaries, 25 resident key vectors and two masks.
    temps = {int(m[1]) for s in loop if (m := re.match(r'^\w+ [vd](\d+)', s))}
    assert temps == {23, 27, 28, 29, 30}
    vectors = {int(n) for s in loop for n in re.findall(r'\b[vd](\d+)', s)}
    assert vectors == set(range(32))
    for op in ('rev16 ', 'rev32 '):
        assert sum(s.startswith(op) for s in loop) == 1
    counts = Counter(map(kind, loop))
    mul = sum(s.startswith(('pmull ', 'pmull2 ')) for s in loop)
    families.verify((counts['wide'], counts['move'], counts['scalar'], mul))

    order = ''.join({'wide': 'Q', 'move': 'F', 'scalar': ''}[kind(s)] for s in loop)
    assert families.ordered_bound(order) == 156
    print('PASS fixed SIMD order needs 156 cycles even without scalar work')
    writes = {}
    for i, line in enumerate(loop * 2):
        cycle = 156 * (i // len(loop)) + times[i % len(loop)]
        op, operands = line.split(' ', 1)
        if op == 'b.hs':
            dest, inputs = [], ['flags']
        else:
            # Dn aliases Vn. In a high-lane FMOV the low half survives.
            regs = re.findall(r'\b[xvd]\d+', operands)
            dst, *inputs = [reg.replace('d', 'v') for reg in regs]
            dest = [dst]
            if op == 'bfi' or (op == 'fmov' and operands.startswith('v')):
                inputs.insert(0, dst)
            if op == 'subs':
                dest.append('flags')
            if op in ('ldr', 'ldur') and '],' in operands:
                dest.append(inputs[0])

        for j, reg in enumerate(inputs):
            if reg in writes:
                start, producer = writes[reg]
                shifted = op == 'bfi' or (j == 1 and (', ls' in operands or ', ror' in operands))
                gap = spacing(reg, producer, op, shifted)
                assert cycle - start >= gap, (cycle, line, reg, producer, start, gap)
        for reg in dest:
            assert reg not in writes or writes[reg][0] < cycle, (cycle, reg)
            writes[reg] = (cycle, op)

    print('PASS 311 instructions, 130 wide/scalar, 23 FMOV/FMOV, '
          '2 FMOV/scalar, 1 single wide')
    print('PASS register use and dependencies across two 156-cycle iterations')


def check_object(path, asm):
    """Match the assembled source, supplied object and measured user loop."""
    prefix = os.environ.get('CROSS_COMPILE', 'aarch64-linux-gnu-')
    dis = subprocess.check_output([prefix + 'objdump', '-d', '--disassemble=' + SYMBOL,
                                   path], text=True)
    branch, = re.findall(r'^\s*([0-9a-f]+):\s+[0-9a-f]{8}\s+b\.(?:cs|hs)\s+([0-9a-f]+)\s+<',
                         dis, re.M)
    end, start = (int(addr, 16) for addr in branch)
    words = {int(addr, 16): int(word, 16).to_bytes(4, 'little')
             for addr, word in re.findall(r'^\s*([0-9a-f]+):\s+([0-9a-f]{8})\s', dis, re.M)}
    raw = b''.join(words[i] for i in range(start, end + 4, 4))
    with tempfile.TemporaryDirectory() as tmp:
        obj, binary = Path(tmp) / 'loop.o', Path(tmp) / 'loop.bin'
        subprocess.run([prefix + 'as', '-march=armv8-a', '-o', obj, '-'],
                       input=asm, check=True, text=True)
        subprocess.run([prefix + 'objcopy', '-j', '.text', '-O', 'binary', obj, binary],
                       check=True)
        assert raw == binary.read_bytes(), 'kernel loop differs from patch'
    assert hashlib.sha256(raw).hexdigest() == MEASURED, 'loop differs from benchmark'
    print(f'PASS {len(raw)} kernel loop bytes match patch and benchmark')


def check_mca(binary, asm, schedule):
    def run(n, *options):
        cmd = [binary, '-mtriple=aarch64', '-mcpu=cortex-a53', '-instruction-info=false',
               '-resource-pressure=false', f'-iterations={n}', *options]
        return subprocess.check_output(cmd, text=True, input=asm)

    times = [int(re.search(r'Total Cycles:\s+(\d+)', run(n))[1]) for n in (2, 102)]
    assert times[1] - times[0] == 15600, times
    trace = run(3, '-timeline', '-timeline-max-cycles=800')
    rows = [s for s in trace.splitlines() if re.match(r'^\[\d+,\d+\].*D', s)]
    assert len(rows) == 3 * len(schedule)
    for i, row in enumerate(rows):
        assert row.startswith('[%d,%d]' % divmod(i, len(schedule)))
        assert row.index('D') - rows[0].index('D') == 156 * (i // len(schedule)) + schedule[i % len(schedule)], row
    print(f'PASS llvm-mca 933 dispatches, cycles {times} for 2 and 102 iterations')


def main():
    if not __debug__:
        raise SystemExit('Run without -O or PYTHONOPTIMIZE to enable checks')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--patch', type=Path, default=PATCH)
    parser.add_argument('--pairs', action='store_true', help='list instructions by issue cycle')
    parser.add_argument('--object', type=Path, help='check the built ghash-ce-core.o')
    parser.add_argument('--mca', type=Path, help='llvm-mca with the documented A53 model')
    parser.add_argument('--prefix', action='store_true',
                        help='exhaust delayed SIMD prefixes using a host C++17 compiler')
    args = parser.parse_args()
    program = read_patch(args.patch)
    code, labels, _ = program
    loop = code[labels['.Lfour_loop']:code.index('b.hs .Lfour_loop') + 1]
    asm = '.text\n.Lfour_loop:\n' + '\n'.join(loop) + '\n'
    times, slots = schedule(loop)
    check_schedule(loop, times)
    if args.pairs:
        for cycle, pair in enumerate(slots):
            print(f'{cycle:3}  {pair[0]:40} {" ".join(pair[1:])}'.rstrip())
    if args.object:
        check_object(args.object, asm)
    if args.mca:
        check_mca(args.mca, asm, times)
    algebra.verify(program)
    vector.verify()
    gap = feedback.distances(loop, times)
    if args.prefix:
        vector.prefixes(gap - 1)


if __name__ == '__main__':
    main()
