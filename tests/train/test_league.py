"""The league generation loop (branch ``train-league``; G4 stages-4/5 plan §3.3, §4.4; ``docs/training/LEAGUE.md``).

No search, measurement or evaluation runs here (docs/AGENT_RULES.md §1): a planted :class:`Runner` returns planted
search states, line searches, exploitability reports and paired summaries, and writes the files the real tools
write. Pinned: two generations end to end give the same ``league.json`` on two runs (and with another worker count);
a state truncated after the first phase resumes to the same digest without re-running finished work; the gate's
G1-G4 decisions on planted numbers (accept, each refusal, the "no new hole" test); a refused candidate leaves the
registry unchanged and the pool grown, and the next generation re-plans with the other mode set; the stop rule; the
final command's arguments; the reports; ``champions.register`` lineage; the planner keyword's default byte-equality;
the paired-run bot spec (``search@<b> --ablate behaviour=<c>`` would play ``<b>`` in both arms)."""

from __future__ import annotations

import json
import pickle
import shutil
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from bloonsim.decision import champions
from bloonsim.eval.exploit import ExploiterGenome, save_genome
from bloonsim.eval.exploit_search import SearchState, read_pool, save_state, write_pool
from bloonsim.eval.mixture import append_history, build_mixture, history_row, save_mixture
from bloonsim.eval.stats import wilson
from bloonsim.train import league as L

HELD = ("offside", "shipwreck", "hydro_dam")
TRAIN = ("park", "the_rift")
MEMBERS = {
    "br_killfinder": ("br:killfinder", ["stage1", "br"], (7, 0, 13)),
    "br_10x": ("br:killfinder,kill_finder_forks=240,kill_period_s=1.0,kill_finder_refine=60,kill_save_payouts=4",
               ["stage1", "br"], (12, 0, 8)),
    "br_bank18": ("br:killfinder,bank_until=18", ["stage1", "br"], (10, 0, 10)),
    "br_4x": ("br:killfinder,kill_finder_forks=120,kill_period_s=1.5,kill_finder_refine=30,kill_save_payouts=2",
              ["stage4", "br"], None),
}


def _cell(w, d, l):  # noqa: E741
    n = w + d + l
    return {"games": n, "member_wdl": [w, d, l], "rate": (w + 0.5 * d) / n, "wilson": list(wilson(w + 0.5 * d, n))}


def _stats(w, d, l, maps):  # noqa: E741
    st = _cell(w * len(maps), d * len(maps), l * len(maps))
    st["by_map"] = {m: _cell(w, d, l) for m in maps}
    st["killing_families"] = {}
    return st


def _scores(wins, n):
    return [1.0] * wins + [0.0] * (n - wins)


class Planted(L.Runner):
    """Planted entry points (module docstring); ``pairs[member] = (base wins, candidate wins)`` of the bot's arms,
    ``measure_wins[member]`` = the member's wins of 12 measured games, ``held[member]`` = the candidate's
    held-deaths."""

    def __init__(self, *, workers=None, pairs=None, measure_wins=None, held=None, g1=True):
        super().__init__(workers=workers)
        self.pairs = pairs or {}
        self.measure_wins = measure_wins or {}
        self.held = held or {}
        self.g1 = g1
        self.calls: dict[str, int] = {}

    def _count(self, k):
        self.calls[k] = self.calls.get(k, 0) + 1

    def stamp(self):
        return {"date": "2026-10-23", "commit": "planted"}

    def search(self, cfg, *, resume):
        sp = Path(cfg.out_dir) / "search.json"
        if resume and sp.is_file():
            from bloonsim.eval.exploit_search import load_state as load_search

            return load_search(sp)
        self._count("search")
        st = SearchState(cfg=cfg.run_key())
        pool = read_pool(cfg.pool_path)
        for k, op in ((1, "kill_budget"), (2, "bank_shift")):
            g = ExploiterGenome(name=f"xs_g1_{k}", kill=(("kill_save_payouts", 2 + k),), parent=sorted(cfg.start_members)[0])
            acc = k == 1
            st.genomes[g.name] = {"genome": g.to_dict(), "origin": "mutant", "generation": 1, "op": op,
                                  "screen": {"score": 0.7 - 0.1 * k}, "confirm": {"wilson": [0.45, 0.8]} if acc else None,
                                  "accepted": acc}
            if acc:
                p = save_genome(g, Path(cfg.genome_dir) / f"{g.name}.json")
                st.genomes[g.name]["file"] = str(p)
                row = {"spec": f"br:killfinder,genome={p}", "tags": ["stage1-search"], "added": "2026-10-23",
                       "duplicate_of": None, "history": []}
                append_history(row, history_row(_stats(9, 0, 3, cfg.maps), champion_id=cfg.champion_id, seed=1,
                                                maps=cfg.maps, source="search-confirm", commit="planted"))
                pool["members"][g.name] = row
        write_pool(cfg.pool_path, pool)
        st.generation, st.stopped = int(cfg.generations), "generations"
        st.best = {"name": "xs_g1_1", "lb": 0.45, "source": "search"}
        save_state(st, sp)
        return st

    def search_lines(self, **kw):
        from bloonsim.decision.lines import strategy_line

        self._count("search_lines")
        self.last_lines = kw

        class Ev:
            def __init__(self, k):
                self.k = k

            def key(self):
                return (self.k,)

        base = strategy_line("meta", rushes=False)
        return {m: SimpleNamespace(start=Ev(5), best=Ev(3), best_line=replace(base, name=f"meta+{m}+g1", map_name=m,
                                                                               meta={"search": {"seed": kw["seed"]}}))
                for m in kw["maps"]}

    def counter_positions(self, streams_path, out_prefix, *, n, rounds, seed):
        p = Path(f"{out_prefix}.positions.jsonl")
        p.write_text(json.dumps({"n": n, "rounds": list(rounds), "seed": seed}) + "\n")
        return str(p)

    def counter_label(self, argv):
        self._count("counter_label")
        Path(argv[argv.index("--out") + 1]).write_bytes(b"planted")

    def counter_build(self, argv):
        from bloonsim.decision.counters import write_table

        name = argv[argv.index("--name") + 1]
        row = {"family": "F1-2", "round": 18, "plan_family": "ZebraGroup|spaced", "n": 4,
               "fix": {"label": "new:Bloonchipper", "kind": "new", "cost": 600.0, "actions": []}, "held_frac": 1.0,
               "lives_lost_max": 0, "leak_margin_ticks": None, "alternatives": [], "flagged": False}
        write_table({"schema": 1, "name": name, "built": {"positions": 4, "plan_families": ["ZebraGroup|spaced"]},
                     "rows": [row]}, argv[argv.index("--out") + 1])

    def exploitability(self, argv):
        self._count("exploitability")
        a = lambda f: argv[argv.index(f) + 1]  # noqa: E731
        members = a("--members").split(",")
        cid = int(a("--champion-id"))
        maps = a("--maps").split(",")
        stats = {}
        for n in members:
            w = int(self.measure_wins.get(n, 4))
            stats[n] = _stats(w, 0, 12 - w, maps)
        ranked = sorted(members, key=lambda n: (-stats[n]["wilson"][0], n))
        top = ranked[: int(a("--top"))]
        blk = {"maps": maps, "members": {n: {k: stats[n][k] for k in ("games", "member_wdl", "rate", "wilson")}
                                         for n in members}}
        bu = max(members, key=lambda n: (stats[n]["wilson"][1], n))
        blk["best_upper_bound"] = {"member": bu, "rate": stats[bu]["rate"], "wilson": stats[bu]["wilson"]}
        blk["best_by_lower_bound"] = {"member": ranked[0], "rate": stats[ranked[0]]["rate"],
                                      "wilson": stats[ranked[0]]["wilson"]}
        pool_path = a("--pool")
        pool = read_pool(pool_path)
        for n in members:
            append_history(pool["members"][n], history_row(stats[n], champion_id=cid, seed=int(a("--seed")), maps=maps,
                                                           source="league-measure", commit="planted"))
        write_pool(pool_path, pool)
        Path(a("--streams-out") + ".streams.pkl").parent.mkdir(parents=True, exist_ok=True)
        Path(a("--streams-out") + ".streams.pkl").write_bytes(b"planted")
        rep = {"members": {n: {"spec": "-", "stats": stats[n]} for n in members}, "top": top,
               "blocks": {"held_out": blk}, "duplicates": {}, "near_duplicates": []}
        Path(a("--out") + ".json").write_text(json.dumps(rep))
        return rep

    def evaluate(self, argv):
        self._count("evaluate")
        a = lambda f: argv[argv.index(f) + 1]  # noqa: E731
        member = a("--opponent").split(":", 1)[1]
        n = int(a("--max-games"))
        bw, cw = self.pairs.get(member, (18, 21))
        base = [{"index": i, "score": s} for i, s in enumerate(_scores(bw, n))]
        var = [{"index": i, "score": s} for i, s in enumerate(_scores(cw, n))]
        summary = {"games": n, "records": base,
                   "ablations": [{"flag": a("--ablate"), "records": var, "pair_elo": {"elo": 30.0, "lo": -10.0,
                                                                                      "hi": 70.0}}]}
        Path(a("--json")).write_text(json.dumps(summary))
        return summary

    def death_audit(self, summary, logs):
        k = int(self.held.get(Path(logs).name, 0))
        return {"arms": {"base": {"held_deaths": []}, "v1:" + summary["ablations"][0]["flag"]:
                         {"held_deaths": [{"index": i} for i in range(k)]}}}

    def unit_gate(self, behaviour):
        return {"passed": self.g1, "source": "planted"}


def _world(root: Path) -> tuple[L.Locations, L.LeagueCfg]:
    """A planted pool, registry (champion 0 = default), mixture lg0 and empty output folders under ``root``."""
    if root.exists():
        shutil.rmtree(root)
    for d in ("mixtures", "behaviours", "counters", "plans", "genomes", "results"):
        (root / d).mkdir(parents=True)
    members = {}
    for n, (spec, tags, wdl) in MEMBERS.items():
        row = {"spec": spec, "tags": tags, "added": "2026-10-21", "duplicate_of": None, "history": [],
               "champion_id": None, "stats": None}
        if wdl:
            append_history(row, history_row(_stats(*wdl, TRAIN + HELD), champion_id=0, seed=7, maps=TRAIN + HELD,
                                            source="migrated", commit="9d87cf1"))
        members[n] = row
    write_pool(root / "pool.json", {"schema": 3, "_doc": ["planted"], "members": members})
    champions.register(root / "champions.json", behaviour="default", note="champion 0", commit="planted",
                       champion_id=0, date="2026-10-19")
    rows = {k: v for k, v in read_pool(root / "pool.json")["members"].items()}
    save_mixture(build_mixture(rows, 0, name="lg0", meta="uniform", built={"date": "2026-10-23"}),
                 root / "mixtures" / "lg0.json")
    (root / "stage1.streams.pkl").write_bytes(b"planted")
    loc = L.Locations(pool=str(root / "pool.json"), mixture_dir=str(root / "mixtures"),
                      registry=str(root / "champions.json"), behaviours_dir=str(root / "behaviours"),
                      counters_dir=str(root / "counters"), plans_dir=str(root / "plans"),
                      genome_dir=str(root / "genomes"), results_dir=str(root / "results"))
    cfg = L.LeagueCfg(counter_streams0=str(root / "stage1.streams.pkl"))
    return loc, cfg


def _league(root, runner, *, resume=False):
    loc, cfg = _world(root) if not resume else (_locs(root), None)
    return L.League(root / "run", runner, cfg=cfg, loc=loc, resume=resume, start_champion="default", run="t")


def _locs(root):
    return L.Locations(pool=str(root / "pool.json"), mixture_dir=str(root / "mixtures"),
                       registry=str(root / "champions.json"), behaviours_dir=str(root / "behaviours"),
                       counters_dir=str(root / "counters"), plans_dir=str(root / "plans"),
                       genome_dir=str(root / "genomes"), results_dir=str(root / "results"))


def _two_generations(root, runner):
    lg = _league(root, runner)
    lg.generation(1, ("oracle", "replan"))
    lg.generation(1, ("measure", "accept"))
    lg.generation(2, L.PHASES)
    return lg


# ----------------------------------------------------------------------------------------------------------------
# the loop end to end, its state and its resume
# ----------------------------------------------------------------------------------------------------------------

def test_two_generations_end_to_end_same_state_twice(tmp_path):
    root = tmp_path / "w"
    a = _two_generations(root, Planted())
    sa = a.state.digest()
    st = a.state
    g1, g2 = st.gen(1), st.gen(2)
    # generation 1: champion 0 in, the candidate accepted and registered with its lineage
    assert (g1["champion_in"], g1["champion_in_id"], g1["candidate"], g1["candidate_id"]) == ("default", 0, "lg1", 1)
    o = g1["phases"]["oracle"]
    assert sorted(o["accepted"]) == ["lg1_xs_g1_1"] and o["accepted"]["lg1_xs_g1_1"]["search_name"] == "xs_g1_1"
    assert o["start_members"] == ["br_10x", "br_bank18", "br_killfinder"]
    pool = read_pool(root / "pool.json")["members"]
    assert pool["lg1_xs_g1_1"]["tags"] == ["league", "league-g1"]
    assert pool["lg1_xs_g1_1"]["history"][0]["source"] == "search-confirm"
    assert "xs_g1_1" not in pool  # the search's own names never reach the pool
    assert (root / "genomes" / "lg1_xs_g1_1.json").is_file()
    rp = g1["phases"]["replan"]
    assert rp["modes"] == ["lines", "counters"] and rp["rule"] is None
    assert rp["plans"]["opponent"] == "br_10x@rung0" and sorted(rp["plans"]["maps"]) == ["park", "the_rift"]
    assert (root / "plans" / "league_g1" / "park.json").is_file()
    assert rp["counter_table"]["merged"]["name"] == "lg1" and rp["counter_table"]["base"] is None
    assert rp["candidate"]["overrides"] == {"counter.table": str((root / "counters" / "lg1.json.gz").resolve()),
                                            "plans.suffix": "league_g1"}
    # champion 0 has no counter hook: counter.table flagged; plans.suffix is read by the player's Planner
    # (train-followups) and league_g1/ holds the lines: not flagged
    assert [x.split(":")[0] for x in rp["candidate"]["inert"]] == ["counter.table"]
    ms = g1["phases"]["measure"]
    assert ms["active"] == ["br_10x", "br_4x", "br_bank18", "br_killfinder", "lg1_xs_g1_1"]  # + unmeasured stage4
    assert ms["candidate_id"] == 1 and len(ms["pairs"]) == 3
    acc = g1["phases"]["accept"]
    assert acc["ok"] and acc["registered"] == 1 and g1["champion_out"] == "lg1" and g1["mixture_out"] == "lg1"
    e = champions.lookup(1, root / "champions.json")
    assert e["lineage"]["parent"] == 0 and e["lineage"]["generation"] == 1 and e["lineage"]["mixture"] == "lg0"
    assert e["lineage"]["acceptance"]["g3"]["total"] == 0
    assert [x["id"] for x in champions.lineage(1, root / "champions.json")] == [1, 0]
    # generation 2 starts from lg1 against mixture lg1 (built from the candidate's measurement)
    assert (g2["champion_in"], g2["champion_in_id"], g2["mixture_in"], g2["candidate_id"]) == ("lg1", 1, "lg1", 2)
    assert g2["phases"]["oracle"]["start_members"] == json.loads((root / "mixtures" / "lg1.json").read_text()
                                                                 )["built"]["active"]
    assert "lg1_xs_g1_1" in g2["phases"]["oracle"]["start_members"]
    assert g2["phases"]["accept"]["ok"]
    # the state holds no absolute path of the run and no date
    text = (root / "run" / "league.json").read_text()
    assert str(root / "run") not in text and "2026-10-23" not in text
    # a second run (another worker count) gives the same state
    b = _two_generations(root, Planted(workers=2))
    assert b.state.digest() == sa


def test_resume_after_a_truncated_state(tmp_path):
    root = tmp_path / "w"
    full = _league(root, Planted())
    full.generation(1, L.PHASES)
    want = full.state.digest()
    calls_full = dict(full.runner.calls)
    # again, stopped after the oracle: the state file keeps only phase 1, every later file is left in place
    r = Planted()
    lg = _league(root, r)
    lg.generation(1, L.PHASES)
    st = json.loads((root / "run" / "league.json").read_text())
    st["generations"][0]["phases"] = {"oracle": st["generations"][0]["phases"]["oracle"]}
    (root / "run" / "league.json").write_text(json.dumps(st))
    r2 = Planted()
    with pytest.raises(FileExistsError):
        L.League(root / "run", r2, loc=_locs(root))
    lg2 = L.League(root / "run", r2, loc=_locs(root), resume=True)
    lg2.generation(1, L.PHASES)
    assert lg2.state.digest() == want
    # nothing finished is run again: the oracle (state row), the lines / labels (their sub-step files), the
    # measurement (its report and the pool rows exist), the pairs (their json files)
    assert not set(r2.calls) & {"search", "search_lines", "counter_label", "exploitability", "evaluate"}, r2.calls
    assert calls_full["evaluate"] == 3
    # a resumed run refuses another config
    with pytest.raises(ValueError, match="config differs"):
        L.League(root / "run", Planted(), loc=_locs(root), resume=True, cfg=lg2.cfg.with_(seed=9))
    # phase order is enforced
    lg3 = _league(root, Planted())
    with pytest.raises(ValueError, match="needs oracle"):
        lg3.generation(1, ("replan",))


def test_refused_candidate_keeps_the_champion_and_grows_the_pool(tmp_path):
    root = tmp_path / "w"
    r = Planted(pairs={"br_10x": (21, 18), "br_bank18": (21, 18), "br_killfinder": (21, 18)})
    lg = _league(root, r)
    before = (root / "champions.json").read_bytes()
    lg.generation(1, L.PHASES)
    g1 = lg.state.gen(1)
    acc = g1["phases"]["accept"]
    assert not acc["ok"] and any(x.startswith("G2: mean") for x in acc["reasons"])
    assert (root / "champions.json").read_bytes() == before  # nothing registered
    assert g1["champion_out"] == "default" and g1["champion_out_id"] == 0
    pool = read_pool(root / "pool.json")["members"]
    assert "lg1_xs_g1_1" in pool and pool["lg1_xs_g1_1"]["history"][0]["champion_id"] == 0
    mix = json.loads((root / "mixtures" / "lg1.json").read_text())
    assert mix["champion_id"] == 0 and "lg1_xs_g1_1" in mix["built"]["active"]
    # generation 2: the same champion, the other mode set, a fresh candidate id
    lg.generation(2, ("oracle", "replan"))
    g2 = lg.state.gen(2)
    assert g2["champion_in"] == "default" and g2["candidate_id"] == 2
    assert g2["phases"]["replan"]["modes"] == ["counters"] and "refusal of generation 1" in g2["phases"]["replan"]["rule"]
    assert "plans.suffix" not in g2["phases"]["replan"]["candidate"]["overrides"]


def test_counter_hooks_switch_the_table_on(tmp_path):
    root = tmp_path / "w"
    loc, cfg = _world(root)
    lg = L.League(root / "run", Planted(), cfg=cfg.with_(counter_hooks=("seed_fixes",), replan=("counters",)),
                  loc=loc, start_champion="default", run="t")
    lg.generation(1, ("oracle", "replan"))
    c = lg.state.gen(1)["phases"]["replan"]["candidate"]
    assert c["overrides"]["counter.seed_fixes"] is True and c["inert"] == []
    from bloonsim.decision.behaviour import load_behaviour

    assert load_behaviour(str(root / "behaviours" / "lg1.json")).get("counter.seed_fixes") is True
    with pytest.raises(ValueError, match="counter_hooks"):
        L.League(tmp_path / "run2", Planted(), cfg=cfg.with_(counter_hooks=("everything",), replan=("counters",)),
                 loc=loc, start_champion="default", run="t2").generation(1, ("oracle", "replan"))


# ----------------------------------------------------------------------------------------------------------------
# the gate, the stop rule, the mode rule
# ----------------------------------------------------------------------------------------------------------------

def _measure(pairs, held=None, ub=0.40, wins=3):
    out = {}
    for m, (bw, cw) in pairs.items():
        s = {"records": [{"score": x} for x in _scores(bw, 36)],
             "ablations": [{"records": [{"score": x} for x in _scores(cw, 36)]}]}
        st = L.pair_stats(s)
        st["held_deaths_candidate"] = (held or {}).get(m, 0)
        out[m] = st
    return {"pairs": out, "held_out": {"best_ub": ub, "best_ub_member": "br_10x", "best_wins": wins}}


def test_gate_accepts_and_refuses_each_criterion():
    cfg = L.LeagueCfg()
    ok = {"passed": True}
    three = {"a": (18, 21), "b": (18, 21), "c": (18, 21)}
    d = L.gate(_measure(three), cfg, ok)
    assert d["ok"] and d["reasons"] == [] and d["g2"]["games"] == 108
    assert abs(d["g2"]["mean"] - 9 / 108) < 1e-12 and d["g2"]["ci"][0] > -0.05
    assert d["g4"]["best_ub"] == 0.40
    # G1
    d = L.gate(_measure(three), cfg, {"passed": False, "detail": "2 failed"})
    assert not d["ok"] and d["reasons"] == ["G1: the unit gate did not pass (2 failed)"]
    # G2: the mean below zero
    d = L.gate(_measure({"a": (21, 18), "b": (21, 18), "c": (21, 21)}), cfg, ok)
    assert not d["ok"] and d["reasons"][0].startswith("G2: mean pair score difference")
    # G2: the mean >= 0 but the lower bound <= -0.05 (a noisy tie: 36 pairs, a 6-6 split of the differences)
    noisy = {"records": [{"score": x} for x in [1.0] * 6 + [0.0] * 30],
             "ablations": [{"records": [{"score": x} for x in [0.0] * 6 + [1.0] * 6 + [0.0] * 24]}]}
    st = L.pair_stats(noisy)
    st["held_deaths_candidate"] = 0
    d = L.gate({"pairs": {"a": st}, "held_out": {}}, cfg, ok)
    assert st["mean"] == 0.0 and st["ci"][0] < -0.05
    assert not d["ok"] and d["reasons"] == [f"G2: the 95 % lower bound {st['ci'][0]:+.3f} <= -0.050"]
    # G2: no new hole: the pooled pairs are fine, one member gains more than 0.15 against the candidate
    hole = {"a": (18, 30), "b": (18, 30), "c": (30, 23)}  # c: member rate 0.167 vs base -> 0.361 vs the candidate
    d = L.gate(_measure(hole), cfg, ok)
    assert d["g2"]["mean"] > 0 and d["g2"]["ci"][0] > -0.05
    assert not d["ok"] and len(d["g2"]["holes"]) == 1 and d["g2"]["holes"][0]["member"] == "c"
    assert d["reasons"][0].startswith("G2: new hole: c")
    # exactly 0.15 is not a hole
    d = L.gate(_measure({"a": (18, 18), "c": (24, 18 + 0)}), cfg.with_(g2_hole=1 / 6), ok)
    assert d["g2"]["holes"] == []
    # G3
    d = L.gate(_measure(three, held={"b": 2}), cfg, ok)
    assert not d["ok"] and d["reasons"] == ["G3: 2 held-death(s) of the candidate ({'a': 0, 'b': 2, 'c': 0})"]
    # G4 alone never refuses
    d = L.gate(_measure(three, ub=0.95), cfg, ok)
    assert d["ok"]


def _gen(g, ok, ub=0.4, wins=3, modes=("lines", "counters")):
    return {"g": g, "candidate_id": g, "phases": {"replan": {"modes": list(modes)},
                                                  "accept": {"done": True, "ok": ok,
                                                             "g4": {"best_ub": ub, "best_ub_member": "br_10x",
                                                                    "best_wins": wins}}}}


def test_stop_rule_and_mode_rule():
    st = L.LeagueState(run="t", cfg=L.LeagueCfg(generations=3), start_champion="default")
    assert L.stop_reason(st) is None
    st.generations = [_gen(1, True, 0.5), _gen(2, False), _gen(3, True, 0.45)]
    assert L.stop_reason(st) is None
    st.generations.append(_gen(4, True, 0.30))
    assert L.stop_reason(st) == "3 generations accepted"
    st.generations = [_gen(1, True), _gen(2, False), _gen(3, False)]
    assert L.stop_reason(st) == "two consecutive generations refused"
    st.generations = [_gen(1, True, 0.50), _gen(2, True, 0.49)]
    assert L.stop_reason(st).startswith("plateau: G4 0.500 -> 0.490")
    st.generations = [_gen(1, True, 0.50), _gen(2, True, 0.49, wins=0)]  # no held-out member wins: no plateau
    assert L.stop_reason(st) is None
    st.generations = [_gen(1, True, 0.50), _gen(2, True, 0.45)]
    assert L.stop_reason(st) is None
    st.generations.append({"g": 3, "candidate_id": 3, "phases": {"oracle": {"done": True}}})  # unfinished
    assert L.stop_reason(st) is None
    # the mode rule after refusals
    st.generations = [_gen(1, False, modes=("lines", "counters"))]
    assert L.next_modes(st, 2, ("lines", "counters", "policy"))[0] == ["counters", "policy"]
    st.generations = [_gen(1, False, modes=("counters",))]
    assert L.next_modes(st, 2, ("lines", "counters"))[0] == ["lines"]
    st.generations = [_gen(1, True)]
    assert L.next_modes(st, 2, ("counters", "lines")) == (["lines", "counters"], None)
    with pytest.raises(ValueError, match="unknown replan"):
        L.next_modes(st, 2, ("lines", "value"))


# ----------------------------------------------------------------------------------------------------------------
# final, report, specs
# ----------------------------------------------------------------------------------------------------------------

def test_final_command_arguments(tmp_path):
    lg = L.League(tmp_path / "run", Planted(workers=8), start_champion="default", run="league_a")
    with pytest.raises(ValueError, match="no accepted generation"):
        lg.final_argv()
    lg.state.generations = [{**_gen(1, True), "candidate": "lg1"}, {**_gen(2, True), "candidate": "lg2"},
                            {**_gen(3, False), "candidate": "lg3"}]
    argv = lg.final_argv()
    fd = tmp_path / "run" / "final"
    assert argv == ["--bot", "search", "--opponent", "mixture:lg0", "--ablate", "behaviour=lg2", "--maps",
                    "park,the_rift,offside,shipwreck,hydro_dam", "--max-games", "120", "--no-sprt-stop", "--seed", "41",
                    "--log-dir", str(fd / "logs"), "--json", str(fd / "eval.json"), "--md", str(fd / "eval.md"),
                    "--workers", "8"]
    assert lg.final_argv(games=240)[lg.final_argv(games=240).index("--max-games") + 1] == "240"


def test_final_and_reports_render(tmp_path):
    root = tmp_path / "w"
    lg = _two_generations(root, Planted())
    res = lg.final()
    assert res["champion"] == "lg2" and res["games"] == 120 and res["elo_excludes_zero"] is False
    assert res["success"] is False
    paths = L.write_reports(lg.state, lg.loc, header=["Commit `planted`.", ""])
    names = sorted(p.name for p in paths)
    assert names == ["league_t.md", "t_g1.md", "t_g2.md"]
    top = (root / "results" / "league_t.md").read_text()
    assert "| 0 | `default` | br_10x |" in top and "| 1 | `default` -> `lg1` |" in top and "| yes |" in top
    assert "## Final" in top and "not yet" in top
    g1 = (root / "results" / "league" / "t_g1.md").read_text()
    for s in ("## Oracle", "lg1_xs_g1_1", "## Re-plan", "Lines against `br_10x@rung0`", "Counter table `lg1`",
              "## Measure", "## Accept", "**Accepted**", "Mixture `lg1` sha16"):
        assert s in g1, s
    s0 = L.g4_series(lg.state, lg.loc)
    assert [x["g"] for x in s0] == [0, 1, 2] and s0[0]["best_ub_member"] == "br_10x"
    # generation 0's held-out bound pools the three held-out cells of br_10x's stage-1 row (12-0-8 each)
    assert abs(s0[0]["best_ub"] - wilson(36, 60)[1]) < 1e-12


def test_pair_bot_spec_plays_the_candidate_in_the_variant():
    """``search@<b> --ablate behaviour=<c>`` plays ``<b>`` in both arms (``parse_spec`` appends the ``@`` after the
    ablation's ``behaviour=``); the league's base spec puts ``<b>`` in the preset so the variant plays ``<c>``."""
    from bloonsim.decision.config import preset
    from bloonsim.eval.harness import parse_spec, variant_spec

    def plays(spec):
        (_, p), = parse_spec(spec)
        return preset(p["preset"]).behaviour

    loc = L.Locations()
    assert L.pair_bot_spec("default", loc) == "search"
    base = L.pair_bot_spec("test_alt", loc)
    assert base == "search:default,behaviour=test_alt" and plays(base) == "test_alt"
    assert plays(variant_spec(base, "behaviour=s3_base")) == "s3_base"
    assert plays(variant_spec("search", "behaviour=s3_base")) == "s3_base"
    with pytest.raises(ValueError, match="both arms"):  # the pitfall, refused since train-followups
        variant_spec("search@test_alt", "behaviour=s3_base")
    assert L.search_spec("lg1", loc) == "search@lg1" and L.search_spec("default", loc) == "search"


def _tool(name):
    import importlib.util

    spec = importlib.util.spec_from_file_location(f"_t_{name}", Path(__file__).resolve().parents[2] / "tools" /
                                                  f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_phase_commands_parse_in_the_tools(tmp_path):
    """The measurement, pair and final argv the league hands the tools parse there (no run)."""
    root = tmp_path / "w"
    lg = _league(root, Planted(workers=8))
    lg.generation(1, ("oracle", "replan"))
    row = lg.state.gen(1)
    ex = _tool("exploitability")._args(lg.measure_argv(row, ["br_10x", "br_killfinder"]))
    assert ex.bot.startswith("search@") and ex.bot.endswith("lg1.json") and ex.games == 12 and ex.top_games == 36
    assert ex.seed == 101 and ex.champion_id == 1 and ex.update_pool and ex.resume and ex.dedupe
    assert ex.source == "league-measure" and ex.maps == "offside,shipwreck,hydro_dam" and ex.workers == 8
    assert ex.maps_report == ["held_out=offside,shipwreck,hydro_dam"] and ex.pool == str(root / "pool.json")
    ev = _tool("evaluate")._args(lg.pair_argv(row, "br_10x"))
    assert (ev.bot, ev.opponent, ev.max_games, ev.seed, ev.no_sprt_stop) == ("search", "exploiters:br_10x", 36, 101,
                                                                             True)
    assert ev.ablate == f"behaviour={(root / 'behaviours' / 'lg1.json').resolve()}"
    assert ev.json.endswith("pairs/br_10x.json") and ev.log_dir.endswith("pairs/br_10x")


def test_cli_parses_the_section_5_1_commands():
    m = _tool("league")
    a = m._args(["generation", "--run", "league_a", "--gen", "1", "--champion", "c1", "--phase", "oracle,replan",
                 "--replan", "lines,counters", "--workers", "8", "--resume"])
    assert (a.cmd, a.gen, a.phase, a.replan, a.workers, a.resume, a.g1) == ("generation", 1, "oracle,replan",
                                                                            "lines,counters", 8, True, "run")
    a = m._args(["generation", "--run", "league_a", "--gen", "1", "--phase", "measure,accept", "--workers", "8",
                 "--resume"])
    assert a.phase == "measure,accept"
    a = m._args(["loop", "--run", "league_a", "--generations", "5", "--resume"])
    assert a.generations == 5
    assert m._args(["final", "--run", "league_a", "--games", "120", "--workers", "8"]).games == 120
    assert m._args(["report", "--run", "league_a"]).cmd == "report"
    assert m._sets(["seed=3", "training_maps=park,the_rift"]) == {"seed": 3, "training_maps": ["park", "the_rift"]}
    assert L.run_dir_of("league_a") == L.RUNS_DIR / "league_a"


# ----------------------------------------------------------------------------------------------------------------
# the registry keywords, the planner keyword, the factory
# ----------------------------------------------------------------------------------------------------------------

def test_register_lineage_keywords(tmp_path):
    reg = tmp_path / "champions.json"
    e0 = champions.register(reg, behaviour="default", note="c0", commit="x", champion_id=0, date="2026-10-19")
    assert "lineage" not in e0  # no keyword: the entry of today
    with pytest.raises(ValueError, match="parent champion 7"):
        champions.register(reg, behaviour="test_alt", commit="x", date="d", parent=7)
    e1 = champions.register(reg, behaviour="test_alt", note="c1", commit="x", date="2026-10-23", parent=0,
                            generation=1, mixture="lg0", acceptance={"g2": {"mean": 0.1}})
    assert e1["id"] == 1 and e1["lineage"] == {"parent": 0, "generation": 1, "mixture": "lg0",
                                                "acceptance": {"g2": {"mean": 0.1}}}
    assert json.loads(reg.read_text())["champions"][1]["lineage"]["mixture"] == "lg0"
    assert [x["id"] for x in champions.lineage(1, reg)] == [1, 0] and champions.lineage(5, reg) == []


def test_search_lines_opponent_keyword_reaches_evaluate_lines(monkeypatch):
    from bloonsim.decision import planner

    seen = []

    class Ev:
        def key(self):
            return (1,)

        def summary(self):
            return {}

    def fake(items, ecfg=None, **kw):
        seen.append(sorted(kw))
        return [Ev() for _ in items]

    monkeypatch.setattr(planner, "evaluate_lines", fake)
    # [B1 2026-11-05] no default start: the opponent script's line as the offline start, explicitly
    from bloonsim.decision.lines import strategy_line

    start = strategy_line("meta", rushes=False)
    planner.search_lines(["park"], start=start, generations=1, pop=2, seed=1, workers=0, gd=object(),
                         log=lambda *_: None)
    assert seen == [["gd", "workers"]] * 2  # no keyword by default
    seen.clear()
    f = L.ExploiterFactory(label="x@rung0", spec="meta")
    logs = planner.search_lines(["park"], start=start, generations=1, pop=2, seed=1, workers=0, gd=object(),
                                log=lambda *_: None, opponent=f)
    assert seen == [["gd", "opponent", "workers"]] * 2
    assert logs["park"].best_line.meta["search"]["opponent"] == "x@rung0"


@pytest.mark.needs_game_data
def test_search_lines_default_byte_equal_with_and_without_the_keyword(gd):
    """The real 2 x 1 eco search (``kinds=("eco",)``, ``max_round`` 8, no checkpoints; train-value's pattern): the
    same keys, lines and history without the keyword, with ``opponent=None`` and with a factory (the eco kind never
    builds the adversary)."""
    from bloonsim.decision import planner

    from bloonsim.decision.lines import strategy_line

    ecfg = planner.EvalConfig(kinds=("eco",), max_round=8, checkpoints=())
    start = strategy_line("meta", rushes=False)  # [B1] explicit offline start (no default since 2026-11-05)

    def run(**kw):
        logs = planner.search_lines(["park"], start=start, ecfg=ecfg, generations=2, pop=1, seed=1, workers=0,
                                    gd=gd, log=lambda *_: None, **kw)
        lg = logs["park"]
        meta = {k: v for k, v in lg.best_line.meta["search"].items() if k not in ("wall_s", "opponent")}
        return (lg.best.key(), lg.start.key(), lg.generations, lg.evaluated, repr(replace(lg.best_line, meta={})),
                meta)

    a = run()
    assert a == run(opponent=None)
    assert a == run(opponent=L.exploiter_factory(MEMBERS["br_10x"][0], name="br_10x"))


@pytest.mark.needs_game_data
def test_exploiter_factory_pickles_and_builds_at_the_normal_rung(gd):
    from bloonsim.eval.exploit import KILL_BUDGETS
    from bloonsim.eval.players import BestResponsePlayer

    f = L.exploiter_factory(MEMBERS["br_10x"][0], name="br_10x", rung=0)
    assert f.label == "br_10x@rung0" and dict(f.genome["kill"]) == {"kill_save_payouts": 4}
    g = pickle.loads(pickle.dumps(f))
    assert g == f
    p = g()
    assert isinstance(p, BestResponsePlayer) and p.cfg.towers
    own = L.exploiter_factory(MEMBERS["br_10x"][0], name="br_10x", rung=None)
    assert dict(own.genome["kill"])["kill_finder_forks"] == KILL_BUDGETS[-1][0]
    s = L.exploiter_factory("meta", name="meta")
    assert s.genome is None and pickle.loads(pickle.dumps(s))().cfg.towers
