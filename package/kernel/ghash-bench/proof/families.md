# Which four-block GHASH layouts can beat 156 cycles?

**Claim.** The minimum is **156 modeled cycles for 64 bytes** among
the layouts defined here, with one repeated issue schedule per group.
One iteration contains four GHASH blocks, a decrement and a branch.
The [assembly](../../../../target/linux/generic/pending-6.18/910-crypto-arm64-ghash-aggregate-four-blocks.patch)
and [issue trace](README.md#run-the-checks) attain
this bound. The proof combines a resource count with a register and
latency argument. The minimum instruction count alone gives the wrong
answer for the four-register case.

The model assumes integer loads of all eight input limbs, register-resident
keys and masks with fixed remakes, no loop spills or recomputation of
data products, and the instruction recipes below. The enumeration
permits arbitrary scheduling and binary XOR association within each
partial sum. It counts both input pairs independently. Overlap across
the branch is allowed. Each group starts at the same phase in an
integer number of cycles. A longer repeating period, other instruction
recipes, new reduction identities or a different key representation
could change the answer. Setup, tails, memory stalls and interruption
costs are outside the claim.

## Issue model

The model can issue two instructions per cycle and use two 64-bit SIMD
lanes. Q counts wide SIMD operations, F counts lane transfers and G
counts scalar instructions including loads and control flow. A Q uses
both SIMD lanes, an F uses one and a G uses neither. Both limits apply.

```text
cycles >= max(ceil((Q + F + G) / 2), Q + ceil(F / 2))
```

Ignoring dependencies, spills, scalar port conflicts and missed pairs
makes this a lower bound even with arbitrary reordering within a layout.

## Arithmetic choices

Split each 128-bit product at 64 bits, then split each child at 32 bits.
For a split at bit k, multiply the two low parts, the two high parts and
the two sums of parts. Call these products p, q and t. The result is
`p XOR ((p XOR q XOR t) << k) XOR (q << 2k)`.

This gives nine 32-bit products per block. Pack eight in four pairs,
called rows. A and B are the diagonal products of the low and high
64-bit parts. I multiplies the two word sums within each part. M holds
the diagonals for the XOR of the two parts. Z, the ninth product,
multiplies the XORs of all four words. For each row, combine like
partial products from all four blocks before reconstructing the result.

Each row independently chooses a direct 32-bit expansion or a further
16-bit split. The letters identify the exact instruction recipes charged
by [families.py](families.py). PMULL counts include PMULL2 and are a
subset of Q.

| Choice | Paired row | Q | F | G | PMULL |
|---|---|---:|---:|---:|---:|
| D | Direct, both corrections scalar | 31 | 10 | 14 | 16 |
| E | Direct, even correction in NEON | 35 | 8 | 8 | 16 |
| O | Direct, odd correction in NEON | 35 | 8 | 6 | 16 |
| V | Direct, both corrections in NEON | 39 | 6 | 0 | 16 |
| H | Split, scalar join | 28 | 10 | 8 | 12 |
| P | Split, XOR before transfer | 29 | 10 | 6 | 12 |
| C | Split, full NEON join | 33 | 8 | 0 | 12 |

For the direct rows, let R rotate the four bytes of each word, so
output byte i takes input byte (i+1) mod 4. Byte PMULLs produce the
diagonal, even and odd partial vectors.

```text
diagonal = PMULL(X, K)
even     = PMULL(X, R²(K))
odd      = PMULL(X, R(K)) XOR PMULL(R(X), K)
```

Each row uses 16 multiplies, 13 XORs to reach three partial vectors and
two input rotations. Four transfers supply the input and six export the
three vectors. In each 64-bit lane the even correction uses three scalar
instructions, the odd correction four, using shifted XORs and truncating
shifts at 64 bits.

```text
t = ((even XOR (even >> 32)) AND 0xffffffff) << 16
u = (odd << 8) XOR ((odd >> 48) << 24) XOR ((odd >> 48) << 56)
result = diagonal XOR t XOR u
```

Each NEON correction uses a shift, a table lookup and two XORs. It saves
two transfers and the corresponding scalar work. For a split row, apply
the same split identity at bit 16. Each 16-bit product needs two byte
multiplies, one using the byte-swapped key. Packed diagonals and sums
require 12 multiplies, eight combining XORs and two four-operation byte
corrections. Six transfers supply the row and four return the partial
vectors. P adds one vector XOR to save two scalar XORs. C finishes the
join in NEON and returns only two lanes.

Z packs four inputs into one vector. Eight multiplies, five combining
XORs and one rotation give 14 wide operations. Two input transfers
and six exports leave three scalar lane XORs and seven corrections.
Each NEON correction also eliminates one lane XOR.

| Z choice | Q | F | G | PMULL |
|---|---:|---:|---:|---:|
| D | 14 | 8 | 10 | 8 |
| E | 18 | 6 | 6 | 8 |
| O | 18 | 6 | 5 | 8 |
| V | 22 | 4 | 1 | 8 |

The extended search also splits Z at 16 bits. Its packed diagonal
vector needs four multiplies, two folding XORs and four correction
operations. A second vector for the four halfword sums needs two
multiplies and four correction operations. This saves two PMULLs,
giving **54** per group when all four paired rows also split.
Use three input transfers and charge three scalar operations to pack
the four halfword sums from pairs of existing sums (two shifted XORs
and one BFI). Charge this optimistic price even when the matching sums
would be more expensive to obtain.

| Extra Z choice | Q | F | G including packing | PMULL |
|---|---:|---:|---:|---:|
| Y, join in scalar registers | 16 | 7 | 9 | 6 |
| J, XOR before export | 17 | 7 | 8 | 6 |
| T, finish in NEON | 21 | 5 | 4 | 6 |

For Y, export both 128-bit vectors. Fold each into one 64-bit word
with XOR. XOR the two words together, XOR the halves, mask and insert
the cross term with a shifted XOR. These are six scalar operations.
J does the third XOR before export. T also performs the four-operation
shift/table correction before export and folds the two remaining
lanes with one scalar XOR.

## Packing and shared work

Charge eight loads, eight byte reversals, two digest XORs, four limb
XORs, twelve instructions for I and two for loop control. Joining A
and B costs eight scalar instructions, and combining the mixed term
and reducing it costs 22. That gives 66 before forming the two words
for Z. Preparing the halfword sums costs ten per split row. When both
A and B split, reusing their sums reduces the additional cost of I
to six and of M to two.

For each of the two pairs of blocks, choose the original packing
or cross the word sums. An original pair uses two shifted XORs
and a BFI for Z. A crossed pair uses one rotated XOR. For example,
let L be the XOR of the first two words of a block, U the XOR of the
other two, and Z their XOR. Write the low word first.

```text
I0 = (U1, L0)                 I1 = (U0, L1)
I1 XOR ROR64(I0, 32) = (U0 XOR L0, L1 XOR U1) = (Z0, Z1)
```

Permute the corresponding keys and halfword sums the same way.
The four products are XORed before reconstruction. Each term still
appears exactly once. Reading the high result lane first reestablishes
the original limb order. The rotated layout uses one EXT per pair
at setup. A second layout, (L0,U1) and (L1,U0), uses the same loop
counts and an extra REV64 at setup.

Thus shared scalar work is 72, 70 or 68 instructions. We charge no
extra instructions for repairing mismatched packing between rows.
This gives a lower bound even when a particular hybrid cannot be built
at that price.

## Register and latency bound

Use a shared pool of r data temporaries. Each paired row requires six
logical key vectors. Direct Z requires three, split Z four. The latter
has a diagonal key and a halfword-sum key, each in ordinary and reversed
byte order. Charge a rotation mask when any product is direct, a byte
correction mask when any product splits, a halfword correction mask for
C or Z in E, V, T, and an odd correction mask for Z in O, V. Allow other
masks for free. With k keys and m charged masks, at least
`max(0, k + m + r - 32)` wide instructions remake missing vectors per
iteration. This assumes one key or mask per register and one result
per remake. The model does not lend the data registers to permanent keys.

[pressure.py](pressure.py) proves a stronger constraint for H, P and C.
Project the schedule onto just the two diagonal input vectors of a
single split row. Together they require four FMOVs and eight byte
multiplies. The low and high halves each have a normal product and
a product with a byte-swapped key. Track these two sums as D and W.

1. Each column has six completion bits for its two transfers and four
   multiplies. Retain the input register through the last use. The low
   FMOV clears the upper lane, so it comes first. Each multiply can
   issue as soon as its own input lane exists. Both columns can issue
   a transfer in the same cycle.
2. Each product creates one live partial. Any two ready partials in
   the same sum can be XORed, releasing one register. After a multiply,
   that particular result cannot feed an XOR in the next cycle. Record
   its sum for one cycle. All other partials are interchangeable.
3. When W is complete, allow its shift and table correction in either
   order immediately. Both feed D, and the second releases W. Stop
   upon issuing the eighth multiply. All other timing and register
   requirements are relaxed, including key availability and the third
   input column.
4. Minimize unused 64-bit SIMD issue slots. Only charge a cycle when
   this projection holds **all** r temporaries both before and after
   it. A wait costs two, a lone transfer one. An outside data operation
   would need a register on at least one side. A second wait cannot
   clear any additional dependency. Each step either finishes work or
   clears the last multiply delay, so this finite recursion covers all
   orders. No two rows can charge the same full-pool cycle.

| Available temporaries | Can issue all eight products? | Minimum charged half-lanes per split row |
|---:|:---:|---:|
| 3 | No | infeasible |
| 4 | Yes | 3 |
| 5 | Yes | 0 |

As a control, dropping the multiply delay at four registers gives
zero charged half-lanes. To allow key work to fill gaps, take the
**maximum** of the two bounds below. Q0 omits all remakes, Q includes
them and s counts the paired rows that split.

```text
two-issue and SIMD resources = max(Q + F + G, 2Q + F)
four-register projection     = 2Q0 + F + 3s
```

Both are in half-cycles. Round up only after taking the maximum.
With four registers, five layouts have a resource floor of 155 before
the projection. The four permutations of HPPP with Z=D require at least
`(2×129 + 48 + 12)/2 = 159` cycles. PPPP with Z=D requires at least
`(2×130 + 48 + 12)/2 = 160`. Other layouts give the four-register
minimum bound of 157. With three or fewer temporaries every paired
split is infeasible, and the remaining direct rows cost at least
162 cycles even with free key permutations.

## Enumeration and witness

[families.py](families.py) evaluates 7⁴ choices of paired rows, seven
choices for Z and four crossing patterns. This is 67,228 combinations
per budget. Entries are minima of lower bounds. Only a complete schedule
can show a bound is attainable.

| Temporaries | Resource bound alone | Straight | One pair crossed | Both crossed | Best split Z | Twice unrolled, cycles per 128 B |
|---:|---:|---:|---:|---:|---:|---:|
| 3 | 154 | 162 | 162 | 162 | 165 | 324 |
| 4 | 155 | 158 | 157 | 157 | 158 | 312 |
| 5 | 156 | 157 | 156 | 156 | 156 | 310 |
| 6 | 156 | 158 | 157 | 156 | 157 | 312 |
| 7 | 157 | 158 | 158 | 157 | 158 | 313 |

The key remake bound cannot decrease above seven temporaries.
At five temporaries, 20 combinations reach a bound of 156, including
two partial crossings. With both pairs crossed and Z=D, PPPP costs
310 instructions, yet 132 wide instructions plus 48 transfers already
use 156 SIMD cycles. **PHPP with Z=D** shifts the high-limb join to
scalar registers. This adds one instruction and gives the following
attainable schedule.

```text
Q = 3×29 + 28 + 14 + 2             = 131
F = 4×10 + 8                       =  48
G = 3×6 + 8 + 10 + 68 + 28         = 132
cycles >= max(ceil(311/2), 131+24) = 156
```

[verify.py](verify.py) verifies 130 wide/scalar pairs, 23 transfer pairs,
two transfer/scalar pairs and one unpaired wide instruction. It also
checks operand distances across the loop boundary. The loop
uses v23 and v27–v30 as the five temporary vector registers. The two
mask registers are v21 and v25.

### Two groups per branch

The last column charges one decrement and branch for two copies of
the same recipe, without rounding each group separately. It assumes
the same key remakes for each copy. It is a lower bound only. Just
four choices reach 310 cycles per 128 bytes. Each uses five temporaries,
two crossed pairs, Z=D and one H among three P rows. Their 620
instructions would require **every issue slot**. All 96 moves would
have to pair with other moves, since 262 wide operations use all the
other SIMD capacity. The current loop has two transfers paired with
integer work per group, so simply removing every other branch cannot
achieve that schedule. Reordering changes what is possible, as the next check shows.

### Why a fresh vector start cannot reach 155

There are two separate obstacles to 155 cycles.

First, strip all scalar instructions from the [current loop](../../../../target/linux/generic/pending-6.18/910-crypto-arm64-ghash-aggregate-four-blocks.patch)
and keep the SIMD operations in order. Two FMOVs sit between wide
operations with no adjacent transfer. These two single transfers plus
23 transfer pairs and 131 wide operations require 156 cycles. The
cyclic order calculation in [families.py](families.py) checks the
same bound even if scalar scheduling and loop control are free.

Second, consider **reordering** the SIMD work. For this extension use
the four HPPP permutations above, the scalar dataflow of the assembly
with the H join at the chosen row, and the following restrictions.

* Finish all vector work of each group before issuing any vector work
  for the next one. No cycle contains vector operations from different
  groups. Keep the permanent keys and masks resident. Scalar work can
  overlap across any number of groups.
* Keep the two masks, the ordinary keys and all but two of the 14
  transformed keys. Recreate each missing transform once, in one of
  the five temporaries. The 14 are three byte swaps per paired row
  and two permutations for Z. There are 91 ways to choose two. Symmetry
  between the three P rows and between the diagonal columns within a
  split row reduces this to 20 cases. Only the relaxed SIMD problem
  uses these symmetries.
* Use the operation graphs in [vector.py](vector.py). Each P graph
  has two diagonal columns A, B and a halfword-sum column C. The H row
  has two independent graphs, H for its diagonals and T for its sums.
  Here T labels a component of H, distinct from the split-Z option.
  The Z graph uses the direct expansion. Each graph allows arbitrary
  binary XOR association within each partial sum. Both halves of an
  input share one register, and FMOV to the low half precedes FMOV to
  the high half. Each result can overwrite an input at its last use.

**A control with the scalar dependencies removed.** The
[packed SIMD traces](vector-traces.txt) give 11 example schedules,
covering 42 placements by symmetry. Each has 131 wide operations and
24 pairs of transfers in exactly 155 cycles. They fit in five vector
temporaries. The checker reconstructs the XOR operands from ready
partial sums and verifies all live intervals and producer delays.
Each header lists three P graphs, H, T and Z in order. Appended
letters identify the remade keys. Each line covers five cycles. Each
entry gives the graph index and operation, with `+` between transfers
issued together. These traces assume every
input is already available in scalar registers. They establish that
SIMD capacity and register count alone can permit 155 cycles.

**Restore one dependency.** Measure time from the cycle immediately
after the previous group's last vector instruction. That instruction
must export a result to an integer register, since every other result
has a vector consumer. The [feedback checker](feedback.py) follows
the scalar operations between the 22 exports and the next 26 input
transfers in the assembly. It removes the two extra scalar joins of
the H row, treating their results as immediately available from the
sum exports. This also gives a lower bound if another row uses H.

Every export contributes to each of the 11 digest-dependent input
transfers. For each of the 22 × 11 pairs, compute the longest path
through the scalar instructions. The smallest of these distances is
seven cycles. An export at cycle −1 therefore means a dependent
input cannot issue before cycle 6. This bound assumes unlimited scalar
issue capacity and ignores all load latency.

Each paired row needs at least one dependent transfer among its four
diagonal input lanes and at least one among its two sum lanes. The
two input lanes of Z also include a dependent transfer. Give the
scheduler the freedom to choose **any** lane in each set as the last
one. For cycles 0 through 5, forbid only a transfer or pair of transfers
that would complete one of these sets. From cycle 6 onward, lift all
scalar restrictions.

**Exhaust the first 13 cycles.** [prefix.cpp](prefix.cpp) tries
every ready wide operation and every pair of ready transfers, including
pairs within one graph. Each state stores the completed operations and
the previous cycle's instructions. Equal states have equal time because
a packed cycle always consumes two half-lanes. A multiply result needs
two cycles to reach XOR. Other vector operations have latency two
with one cycle of forwarding to XOR and FMOV. A high-lane write also
updates the input register for a later low-lane multiply. One cycle
of history suffices because every multiply feeds a fold. For each sum,
the ready term count equals issued products and correction terms minus
issued folds and any product issued in the immediately preceding cycle.
Every ready term of that sum is interchangeable. Reject states exceeding
five live temporaries after the cycle's reads and writes.

| Longest fully occupied prefix | Key placements |
|---:|---:|
| 5 cycles | 15 |
| 11 cycles | 52 |
| 12 cycles | 24 |

From the proof directory, run `python3 -B verify.py --prefix` to
regenerate the table. A control
with zero delay reaches the 13-cycle horizon. Under the six-cycle
restriction none reaches it. Since 155 cycles would require full SIMD
occupancy throughout, the time between successive groups' last exports
is at least **156 cycles** under these assumptions. Sharing loop control
does not avoid this constraint.

Allowing the next group's independent input lanes to issue before the
last export, pairing transfers across groups, keeping different key
transforms resident, or changing the scalar reduction graph would
require a new analysis. In particular this check leaves the general
two-group resource bound of 310 cycles open.

## Arithmetic and loop verification

[algebra.py](algebra.py) tracks every data and key bit symbolically.
The twisted key for power j is `Kj = z R(H^j) mod P` with
`R(a) = z^127 a(1/z)` and
`P = z^128 + z^127 + z^126 + z^121 + 1`. The reference computes the
convolution, cancels the low 128 coefficients in ascending order with
shifted copies of P, then takes the high half. This gives the required
product divided by z^128 modulo P. The reference uses independent
variables for all four powers. The checker compares all 128 output
bits for zero through four input blocks, including 917,504 data/key
coefficient pairs over the four nonempty paths.

For larger counts, the checker treats each distinct pair of multiply
operands as producing fresh bits. The same operands give the same
bits. It compares the live state after an overlapped group with the
state of a fresh four-block call starting from the previous digest.
The proof covers both three- and four-block starts, all 47 live
registers at the branch, input pointer advancement and both short
tails. The check is inductive because the next group can only observe
this live state.

## Schoolbook and other orders

For four 16-byte products, byte schoolbook needs at least
`4 × 16² / 8 = 128` vector multiplies. One Karatsuba split with
schoolbook children needs `4 × 3 × 8² / 8 = 96`. When each set of
four corresponding vectors is folded by three binary full-width XORs
before reconstruction, the lower bounds become 224 and 168 wide
operations. The folding rule is essential to these bounds.

[orders.txt](orders.txt) records 30 other four-block schedules as
instruction classes in program order. Each character is one Q, F or G.
These include fully recursive Karatsuba, intermediate splits, transpose
and schoolbook variants. Only the recorded orders are compared here.

For a linear sequence, pair the first two adjacent instructions whenever
their lane demand permits. If the second was paired with the third,
moving that pair to the first two preserves the pair count. Induction
gives the minimum cycles ignoring dependencies. For a repeating sequence,
the boundary can be paired or unpaired. The minimum average cost is the
least of the two constant choices and alternating between them, since
these are all simple cycles of the two-state graph.

Only `alt48`, `mix48` and `tr48` have resource bounds below 158. All
three give 157 before considering order. Keeping their recorded orders
raises the bounds to 158, 158 and 159 respectively.
