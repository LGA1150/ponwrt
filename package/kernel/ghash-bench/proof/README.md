# Four-block GHASH on Cortex-A53

[Patch 910](../../../../target/linux/generic/pending-6.18/910-crypto-arm64-ghash-aggregate-four-blocks.patch)
processes four blocks per iteration. Its 311 instructions need at least
**156 cycles per 64 bytes** on a two-wide core. The schedule meets that
bound in the model below. The [A53 measurements](../README.md#current-backport)
give **156.18 cycles** per additional group.

The [multiplication comparison](families.md) establishes the same minimum
for 67,228 layouts per register budget when one four-block group repeats
with its own decrement and branch. It also checks two schoolbook-based
families and 30 fixed orders. Sharing the branch across two groups lowers
the resource bound to 155 cycles per group. The proof rules that out for
the specified schedules with an empty SIMD boundary. Arbitrary overlap
of SIMD work across groups and different arithmetic recipes remain open.

## Run the checks

Run from the PonWrt root with Python 3.9 or newer. The default check uses
only the standard library. It reads the assembly and masks directly from
the patch. Add `--pairs` to print the 156 cycles in issue order.

```sh
python3 -B package/kernel/ghash-bench/proof/verify.py
```

Use `--prefix` to exhaust the first 13 cycles of the
[empty-boundary schedules](families.md#why-a-fresh-vector-start-cannot-reach-155).
It builds a temporary host program with a C++17 compiler (`CXX`, default
`c++`). Use the host compiler when working in a cross-build environment.

The optional checks accept an unstripped kernel object and a custom
`llvm-mca`. Either can run independently. The object check uses GNU
binutils with the prefix in `CROSS_COMPILE`, defaulting to
`aarch64-linux-gnu-`.

```sh
python3 -B package/kernel/ghash-bench/proof/verify.py \
    --object "$KBUILD/arch/arm64/crypto/ghash-ce-core.o" \
    --mca "$LLVM_BUILD/bin/llvm-mca"
```

## Why four blocks give the same digest

For block X, the GHASH update is `Y = (Y XOR X) H`. Distributing
multiplication over XOR gives the following update after four blocks.

```text
(Y XOR X1) H^4 XOR X2 H^3 XOR X3 H^2 XOR X4 H
```

Only the first term needs Y. The next iteration can start work on the
other terms during the previous reduction. The four products share a
single reduction because reduction is linear over GF(2).

The kernel uses reflected coefficients. Let `R(a) = z^127 a(1/z)`.
The reciprocal of the GHASH polynomial is
`P = z^128 + z^127 + z^126 + z^121 + 1`. Substitution gives
`R(ab) = R(a) R(b) z^-127 mod P`. The key setup supplies
`Kj = z R(H^j) mod P`, so the assembly must compute each contribution
as `R(a) Kj z^-128 mod P`.

[algebra.py](algebra.py) assigns independent variables to the 128 bits
of Y, each input block and each Kj. It models the register operations,
including byte polynomial multiplication and the actual table indices.
XOR cancels equal monomials. The checker accepts OR as XOR only when the
two inputs have disjoint support at every bit position. It checks that
each nonzero product is between linear data and key expressions.

The reference forms the polynomial directly by convolution. To divide by
`z^128` modulo P, it cancels coefficients 0 through 127 in ascending
order using shifted copies of P, then takes the upper half. The constant
term of P is one, so this works for any input. Comparing all 128 symbolic
output bits checks every data/key coefficient, including terms that must
vanish. Across the one-, two-, three- and four-block paths there are
`(2 + 3 + 4 + 5) × 4 × 128² = 917,504` such pairs. Zero blocks preserve Y.

## Why the overlap works for longer calls

For a count congruent to three modulo four, the initial group uses
`[0, Y XOR X1, X2, X3]` and reads only three blocks. Other long calls
begin with four. At the branch, `subs` and `b.hs` test whether another
four blocks are available. On exit, masking the counter with three
recovers the remainder even after unsigned underflow.

The second check treats each distinct pair of PMULL operands as producing
fresh symbolic bits. It reuses those bits for identical operands. Equality
under this abstraction also holds for the actual deterministic multiply.

1. Compare a three- or four-block group followed by four more blocks with
   finishing the first update and calling the four-block routine again.
2. At the loop branch the two computations agree on all 47 modeled
   registers read before being overwritten on another iteration or exit.
   The input pointer advances by 64 bytes relative to the previous group.
   The counter only controls how often this transition runs.
3. The same relation therefore holds by induction for any number of full
   groups. Finishing with zero, one or two blocks gives the same result as
   a separate update of that length.

The checker also tracks the input reads, stack balance and restoration
of x19 through x22. It assumes little-endian execution, valid buffers, the
documented key powers and the instruction semantics implemented here.
The C glue, key generation and final padded partial block are covered by
differential tests outside the symbolic proof.

## Why the modeled schedule is optimal for this loop

[verify.py](verify.py) counts from `.Lfour_loop` through the conditional
branch, including all eight scalar loads. The loop uses 131 wide NEON
operations, 48 transfers and 132 scalar instructions. Of the wide
operations, 28 are byte PMULL and 28 are byte PMULL2.

The schedule has 130 wide NEON/scalar pairs, 23 pairs of FMOVs and two
high-lane FMOVs paired with scalar instructions. One wide EOR issues
alone at cycle 153, counting from zero. This takes exactly
`ceil(311 / 2) = 156` cycles. The five vector temporaries are v23 and
v27 through v30. The 25 resident key vectors and two masks fill the
remaining registers. At cycles 62 and 81 the following high-lane writes
pair with scalar operations.

```asm
fmov v27.d[1], x4
eor  x13, x15, x13, lsl #8

fmov v30.d[1], x12
rev  x10, x10
```

All eight input loads still use general-purpose registers. A schedule
using `LDR D` paired with `EOR .8b` is outside this layout model.

The checker tracks register writes across two iterations, including
the post-indexed pointer, flags, tied BFI destination and preserved FMOV
lane. It rejects same-cycle write conflicts and checks producer-to-reader
distances for the instruction forms used here.

* Byte PMULL results take three cycles and other vector results take two.
  Vector EOR and FMOV read one cycle later than an early reader.
* Scalar ALU results need one cycle for a normal operand and two for a
  shifted operand, including either BFI input. A vector-to-scalar FMOV
  adds a cycle. The check allows scalar-to-vector FMOV after one cycle
  and reserves three cycles for loads feeding the ALU.

This is a small in-order issue model with hot data and a predicted
loop branch. The bound excludes setup, final reduction, stalls from
memory and interrupts. Calls of three or more blocks use a 32-byte frame
outside the loop.

### Independent checks

The object check reassembles the extracted loop, compares its 1,244
bytes with the built kernel loop, then verifies the SHA-256 of the
measured loop, `a136c0d6055d7e06850e6b39fd2b3d7f841eb065cf9b68d46daa341dfe2317fe`.

The LLVM replay used LLVM 23.1.8 with regenerated tables from the
[A53 model at fc0be7b2](https://github.com/llvm/llvm-project/blob/fc0be7b22175b60c77e1d0b29b857c59fec34f79/llvm/lib/Target/AArch64/AArch64SchedA53.td).
Give BFMWri and BFMXri their own rule. Move the two byte forms out of
the SHA256SU0rr group and use these two rules.

```tablegen
def : InstRW<[A53WriteISRegSh, A53ReadShifted, A53ReadShifted],
             (instrs BFMWri, BFMXri)>;
def : InstRW<[A53WriteIVecQ_3, A53ReadEarly, A53ReadEarly],
             (instrs PMULLv8i8, PMULLv16i8)>;
```

The unadjusted model predicts 179 cycles. With both changes,
`llvm-mca` reproduces all 933 dispatches over three iterations, including
the unpaired EOR. Two and 102 iterations take 315 and 15,915 cycles.
Subtracting cancels fixed overhead and gives 156 cycles per additional
iteration.

On a Cortex-A53 r0p4, the medians for 1 KiB and 16 KiB calls differ by
240 groups of 64 bytes. The user-mode hardware counters give

```text
cycles/group       = (40063.429384 - 2580.777799) / 240 = 156.17771
instructions/group = (79686.049531 - 5046.003124) / 240 = 311.00019
instructions/cycle = 311.00019 / 156.17771              =   1.99132
```
