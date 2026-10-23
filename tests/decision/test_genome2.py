"""The kill budget as a gene (branch ``train-genome2``; docs/training/G4_STAGES45_PLAN_2026-10-23.md §3.1).

The stage-1 op tuple re-mutates every stage-1 genome to main's children (pinned sha16 over seeds 1-20); the new ops
``kill_budget`` / ``boost_policy`` stay on the rungs and under the cap; the op weights are honoured (a 200-draw
histogram with a pinned seed); the two stage-4 members parse and build a ``BestResponsePlayer`` (no match).
"""

from __future__ import annotations

import hashlib
import json
import math

import pytest

#: main 337ecc5: sha16 of the JSON list ``[name, seed, op, sha16(canonical(child))]`` over the 12 stage-1 /
#: stage1-search genomes x seeds 1-20, ``mutate_genome(g, SearchRng(seed))`` (main's default = the stage-1 tuple)
MAIN_STAGE1_CHILDREN = "3fd8c3cb179cc355"
#: main 337ecc5: the same with each stage-1 op alone, ``[name, op, seed, sha16]`` over seeds 1-5 (360 children)
MAIN_SINGLE_OP_CHILDREN = "847b43cb509ef2e9"
STAGE4 = {"br_4x": (120, 300000, 30, 1.5, 2, None), "br_10x_bank18": (240, 600000, 60, 1.0, 4, (16, 18, "keep"))}


def _stage1_genomes():
    from bloonsim.eval.exploit import genome_from_spec
    from bloonsim.eval.harness import load_exploiter_entries

    rows = load_exploiter_entries()
    names = sorted(n for n, r in rows.items() if {"stage1", "stage1-search"} & set(r.get("tags") or ()))
    assert len(names) == 12
    return [genome_from_spec(rows[n]["spec"], n) for n in names]


def test_stage1_ops_tuple_byte_equal_to_main() -> None:
    from bloonsim.decision.planner import SearchRng
    from bloonsim.eval.exploit import MUTATION_OPS, MUTATION_OPS_V1, canonical, mutate_genome

    assert MUTATION_OPS_V1 == ("bank_shift", "bank_toggle", "trigger_swap", "trigger_param", "save_payouts", "line")
    assert MUTATION_OPS == MUTATION_OPS_V1 + ("kill_budget", "boost_policy")
    out = []
    for g in _stage1_genomes():
        for seed in range(1, 21):
            c = mutate_genome(g, SearchRng(seed), ops=MUTATION_OPS_V1)
            out.append([g.name, seed, c.name.rpartition("~")[2],
                        hashlib.sha256(canonical(c.to_dict()).encode()).hexdigest()[:16]])
    assert hashlib.sha256(json.dumps(out, sort_keys=True).encode()).hexdigest()[:16] == MAIN_STAGE1_CHILDREN
    # every stage-1 op alone (``ops=(op,)``) x seeds 1-5: main's children
    single = []
    for g in _stage1_genomes():
        for op in MUTATION_OPS_V1:
            for seed in range(1, 6):
                c = mutate_genome(g, SearchRng(seed), ops=(op,))
                single.append([g.name, op, seed, hashlib.sha256(canonical(c.to_dict()).encode()).hexdigest()[:16]])
    assert hashlib.sha256(json.dumps(single, sort_keys=True).encode()).hexdigest()[:16] == MAIN_SINGLE_OP_CHILDREN
    # an explicit op tuple draws uniformly (main's rng.choice), the default set by OP_WEIGHTS
    g = _stage1_genomes()[0]
    a = mutate_genome(g, SearchRng(5), ops=MUTATION_OPS)
    b = mutate_genome(g, SearchRng(5), ops=MUTATION_OPS, weights={})
    assert canonical(a.to_dict()) == canonical(b.to_dict())
    assert a.name.rpartition("~")[2] == MUTATION_OPS[SearchRng(5).randrange(len(MUTATION_OPS))]


def test_kill_budget_on_rungs_and_under_the_cap() -> None:
    from bloonsim.decision.planner import SearchRng
    from bloonsim.eval.exploit import (KILL_BUDGET_CAP, KILL_BUDGETS, TICKS_PER_FORK, ExploiterGenome, budget_rung,
                                       canonical, genome_from_spec, genome_key, mutate_genome, set_budget_rung)

    assert KILL_BUDGETS == ((24, 3.0, 6), (48, 2.0, 12), (120, 1.5, 30), (240, 1.0, 60)) and KILL_BUDGET_CAP == 240
    plain = ExploiterGenome(name="p")
    assert budget_rung(dict(plain.kill)) == 0
    deep = genome_from_spec("br:killfinder,kill_finder_forks=48,kill_period_s=2.0", "deep")
    assert budget_rung(dict(deep.kill)) == 1
    assert budget_rung({"kill_finder_forks": 84}) == 1 and budget_rung({"kill_finder_forks": 85}) == 2
    assert budget_rung({"kill_finder_forks": 999}) == 3
    gens = _stage1_genomes() + [plain, deep, genome_from_spec("br:killfinder,kill_finder_forks=999", "over")]
    for g in gens:
        r0 = budget_rung(dict(g.kill))
        seen = set()
        for seed in range(1, 31):
            c = mutate_genome(g, SearchRng(seed), ops=("kill_budget",))
            k = dict(c.kill)
            r1 = budget_rung(k)
            assert abs(r1 - r0) == 1 and c.parent == g.name, (g.name, seed)
            seen.add(r1)
            if r1 == 0:
                assert not {"kill_finder_forks", "kill_period_s", "kill_finder_refine", "kill_finder_ticks"} & set(k)
            else:
                f, per, ref = KILL_BUDGETS[r1]
                assert (k["kill_finder_forks"], k["kill_period_s"], k["kill_finder_refine"], k["kill_finder_ticks"]) \
                    == (f, per, ref, f * TICKS_PER_FORK)
            assert int(k.get("kill_finder_forks", 24)) <= KILL_BUDGET_CAP
            # every other gene unchanged
            other = {a: b for a, b in k.items() if not a.startswith(("kill_finder_forks", "kill_period_s",
                                                                       "kill_finder_refine", "kill_finder_ticks"))}
            assert other == {a: b for a, b in dict(g.kill).items() if a not in (
                "kill_finder_forks", "kill_period_s", "kill_finder_refine", "kill_finder_ticks")}
            assert (c.bank, c.trigger, c.line, c.base) == (g.bank, g.trigger, g.line, g.base)
        # both neighbours are reached from an inner rung, the one neighbour from an end rung
        assert seen == {r for r in (r0 - 1, r0 + 1) if 0 <= r < len(KILL_BUDGETS)}, g.name
    # deterministic for a seed
    a = [canonical(mutate_genome(deep, SearchRng(s), ops=("kill_budget",)).to_dict()) for s in range(1, 11)]
    assert a == [canonical(mutate_genome(deep, SearchRng(s), ops=("kill_budget",)).to_dict()) for s in range(1, 11)]
    # rung 0 is the one form of the default budget: br_killfinder_deep one rung down is the plain br
    down = set_budget_rung(dict(deep.kill), 0)
    assert down == {} and genome_key(ExploiterGenome(name="x", kill=tuple(down.items()))) == genome_key(plain)
    # a long chain of default draws never leaves the cap
    rng, cur = SearchRng(11), _stage1_genomes()[0]  # br_10x: on the cap
    for _ in range(300):
        cur = mutate_genome(cur, rng)
        assert int(dict(cur.kill).get("kill_finder_forks", 24)) <= KILL_BUDGET_CAP
        assert budget_rung(dict(cur.kill)) in range(len(KILL_BUDGETS))


def test_boost_policy_one_gene() -> None:
    from bloonsim.decision.planner import SearchRng
    from bloonsim.eval.exploit import BOOST_CHOICES, BOOST_DEFAULTS, mutate_genome

    assert BOOST_CHOICES == {"kill_finder_assume_ready": (False, True), "kill_finder_margin": (0.0, 0.1)}
    for g in _stage1_genomes():
        names = set()
        for seed in range(1, 41):
            c = mutate_genome(g, SearchRng(seed), ops=("boost_policy",))
            before = {k: dict(g.kill).get(k, BOOST_DEFAULTS[k]) for k in BOOST_CHOICES}
            after = {k: dict(c.kill).get(k, BOOST_DEFAULTS[k]) for k in BOOST_CHOICES}
            diff = [k for k in BOOST_CHOICES if before[k] != after[k]]
            assert len(diff) == 1 and after[diff[0]] in BOOST_CHOICES[diff[0]]
            names.add(diff[0])
            for k in BOOST_CHOICES:  # a default value is absent (one form per behaviour)
                assert dict(c.kill).get(k, "absent") != BOOST_DEFAULTS[k]
            rest = {k: v for k, v in dict(c.kill).items() if k not in BOOST_CHOICES}
            assert rest == {k: v for k, v in dict(g.kill).items() if k not in BOOST_CHOICES}
        assert names == set(BOOST_CHOICES)
    # toggling twice comes back
    from bloonsim.eval.exploit import ExploiterGenome, genome_key

    g = ExploiterGenome(name="b", kill=(("kill_finder_assume_ready", True),))
    c = mutate_genome(g, SearchRng(1), ops=("boost_policy",))
    if "kill_finder_margin" not in dict(c.kill):
        assert genome_key(c) == genome_key(ExploiterGenome(name="b"))


def test_op_weights_histogram() -> None:
    from bloonsim.decision.planner import SearchRng
    from bloonsim.eval.exploit import MUTATION_OPS, OP_WEIGHTS, mutate_genome, op_probabilities

    assert OP_WEIGHTS == {"save_payouts": 0.5}
    p = op_probabilities()
    assert list(p) == list(MUTATION_OPS) and math.isclose(sum(p.values()), 1.0)
    assert math.isclose(p["save_payouts"], 0.5 / 7.5) and math.isclose(p["kill_budget"], 1 / 7.5)
    g = _stage1_genomes()[1]  # br_bank13: every op applies
    rng = SearchRng(20261023)
    counts = {o: 0 for o in MUTATION_OPS}
    n = 200
    for _ in range(n):
        counts[mutate_genome(g, rng).name.rpartition("~")[2]] += 1
    for o, q in p.items():
        sigma = math.sqrt(n * q * (1 - q))
        assert abs(counts[o] - n * q) <= 2 * sigma, (o, counts[o], n * q, sigma)
    assert counts["save_payouts"] < min(c for o, c in counts.items() if o != "save_payouts")
    # weights: zero weight is never drawn; negative refused
    rng = SearchRng(3)
    assert {mutate_genome(g, rng, weights={o: 0.0 for o in MUTATION_OPS if o != "bank_shift"}).name
            for _ in range(20)} == {f"{g.name}~bank_shift"}
    with pytest.raises(ValueError):
        mutate_genome(g, SearchRng(1), weights={"line": -1.0})


@pytest.mark.needs_game_data
def test_stage4_members_parse_and_build() -> None:
    from bloonsim import fast
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.eval.exploit import budget_rung, genome_from_spec
    from bloonsim.eval.harness import exploiter_names, load_exploiter_entries, parse_spec, player_spec
    from bloonsim.eval.players import BestResponsePlayer, build_inner

    why = fast.extension_problem()
    if why is not None:
        pytest.skip(f"C++ extension unavailable: {why.label}")
    gd = load_game_data()
    rows = load_exploiter_entries()
    assert exploiter_names("@stage4") == sorted(STAGE4)
    for n, (forks, ticks, refine, period, save, bank) in STAGE4.items():
        assert set(rows[n]["tags"]) == {"stage4", "br"} and "stats" not in rows[n]
        p = build_inner(player_spec(parse_spec(rows[n]["spec"])[0][1], 6, 0, 0), gd)
        assert isinstance(p, BestResponsePlayer) and p.mode == "killfinder"
        s = p.scfg
        assert (s.kill_finder_forks, s.kill_finder_ticks, s.kill_finder_refine, s.kill_period_s,
                s.kill_save_payouts) == (forks, ticks, refine, period, save)
        assert (None if p.bank is None else (p.bank.from_round, p.bank.until_round, p.bank.builds)) == bank
        assert p.trigger is None and p.exploiting == (bank is not None)
        g = genome_from_spec(rows[n]["spec"], n)
        assert budget_rung(dict(g.kill)) == (2 if n == "br_4x" else 3)
    # br_10x_bank18 = br_10x + the bank: the same kill settings
    assert dict(genome_from_spec(rows["br_10x_bank18"]["spec"], "a").kill) == \
        dict(genome_from_spec(rows["br_10x"]["spec"], "a").kill)
