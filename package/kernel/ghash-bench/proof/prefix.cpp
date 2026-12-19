// SPDX-License-Identifier: GPL-2.0-only
// Exhaust the fully packed SIMD prefixes of one group, starting empty.
// The input is the graph emitted by vector.py. No search cutoffs or
// claims about paths beyond the requested horizon.
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <iostream>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

using Bits = std::uint64_t;
constexpr int Parts = 6, Registers = 5;
int count(Bits x) { return __builtin_popcountll(x); }
Bits lowest(Bits x) { return x & -x; }

struct Op {
    Bits bit, needs, early, users;
};
struct Fold {
    Bits terms, nodes;
};

struct Part {
    Bits moves, mul, diagonal, sums;
    std::vector<Op> ops;
    std::vector<Fold> folds;

    // A partial XOR sum uses one register for each uncombined term.
    // A completed sum is an ordinary value with explicit users.
    int live(Bits done) const {
        int n = 0;
        for (const auto &op : ops)
            n += (done & op.bit) && (op.users & ~done);
        for (auto f : folds)
            if (f.nodes & ~done)
                n += count(f.terms & done) - count(f.nodes & done);
        return n;
    }

    Bits ready(Bits done, Bits previous) const {
        Bits choices = 0;
        for (const auto &op : ops)
            if (!(done & op.bit) && !(op.needs & ~done) && !(op.early & previous))
                choices |= op.bit;
        for (auto f : folds) {
            // Multiply results take two cycles to reach an XOR. All
            // the other terms are usable after just one cycle.
            int available = count(f.terms & done & ~(previous & mul))
                          - count(f.nodes & done);
            if (available >= 2)
                choices |= lowest(f.nodes & ~done);
        }
        return choices;
    }
};

struct State {
    std::array<Bits, Parts> done{}, prev{};
    bool operator==(const State &b) const { return done == b.done && prev == b.prev; }
};
struct Hash {
    std::size_t operator()(const State &s) const {
        Bits h = 0;
        for (int i = 0; i < Parts; ++i) {
            h = (h ^ s.done[i]) * 1099511628211ULL;
            h = (h ^ s.prev[i]) * 1099511628211ULL;
        }
        return h;
    }
};

struct Search {
    std::array<const Part *, Parts> part;
    std::unordered_set<State, Hash> seen;
    int delay, horizon, longest = 0;

    void visit(const State &s, int t) {
        if (longest == horizon || !seen.insert(s).second)
            return;
        longest = std::max(longest, t);
        if (t == horizon)
            return;
        std::array<int, Parts> live;
        int total = 0;
        for (int i = 0; i < Parts; ++i) {
            live[i] = part[i]->live(s.done[i]);
            total += live[i];
        }
        assert(total <= Registers);
        // A transition is either one wide instruction or any pair of
        // ready transfers. Count liveness after both simultaneous reads.
        auto issue = [&](int i, Bits a, int j, Bits b) {
            State u;
            u.done = s.done;
            u.done[i] |= a;
            u.done[j] |= b;
            u.prev[i] |= a;
            u.prev[j] |= b;
            // Each input set needs at least one dependent lane. Allow
            // it to be the last one. Check the whole pair atomically.
            if (t < delay) {
                for (int k : {i, j})
                    for (Bits set : {part[k]->diagonal, part[k]->sums})
                        if (set && !(set & ~u.done[k]))
                            return;
            }
            int n = total + part[i]->live(u.done[i]) - live[i];
            if (i != j)
                n += part[j]->live(u.done[j]) - live[j];
            if (n <= Registers)
                visit(u, t + 1);
        };
        std::vector<std::pair<int, Bits>> half;
        for (int i = 0; i < Parts; ++i) {
            Bits ready = part[i]->ready(s.done[i], s.prev[i]);
            for (; ready; ready &= ready - 1) {
                Bits a = lowest(ready);
                if (a & part[i]->moves) {
                    for (auto [j, b] : half)
                        issue(i, a, j, b);
                    half.emplace_back(i, a);
                } else {
                    issue(i, a, i, 0);
                }
            }
        }
    }
};

int main() {
    int n, nf;
    std::string name;
    std::unordered_map<std::string, Part> graphs;
    while (std::cin >> name && name != "-") {
        auto &g = graphs[name];
        std::cin >> n >> nf >> g.moves >> g.mul >> g.diagonal >> g.sums;
        g.ops.resize(n);
        g.folds.resize(nf);
        for (auto &op : g.ops)
            std::cin >> op.bit >> op.needs >> op.early >> op.users;
        for (auto &f : g.folds)
            std::cin >> f.terms >> f.nodes;
    }
    int delay, horizon;
    while (std::cin >> delay >> horizon) {
        Search search;
        search.delay = delay;
        search.horizon = horizon;
        for (auto &p : search.part) {
            std::cin >> name;
            p = &graphs.at(name);
        }
        search.visit(State{}, 0);
        std::cout << search.longest << std::endl;
    }
}
