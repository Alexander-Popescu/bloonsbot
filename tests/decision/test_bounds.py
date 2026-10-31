"""Opponent cash model and leak tolerance (decision/bounds.py, decision/bounds.json; DESIGN.md section 9)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bloonsim.decision.bounds import (BOUNDS_PATH, PRESETS, OpponentCashModel, leak_tolerance, live_cash, load_bounds,
                                      vuln_tolerance)
from bloonsim.decision.config import preset

ROUNDS = (4, 8, 13, 18)
_SNAPS: dict[str, list] = {}


def _native():
    from bloonsim import fast

    if fast.extension_problem() is not None:
        pytest.skip("C++ extension not built")


def snapshots(gd, map_name: str = "park") -> list:
    """[(round, OpponentBelief copy, true opponent cash)] at the first decision of rounds 4, 8, 13, 18: the stored
    line of the map (else meta) as player 0 against meta, the belief fed with player 0's Observations."""
    import copy

    if map_name in _SNAPS:
        return _SNAPS[map_name]
    from bloonsim.decision.belief import OpponentBelief
    from bloonsim.decision.lines import LinePlayer, stored_line, strategy_line
    from bloonsim.fast import Rollout
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import match_info, new_state
    from bloonsim.match.observation import build_observation
    from bloonsim.match.runner import PlayerSlot
    from bloonsim.players.scripted import ScriptedPlayer, load_strategy

    line = stored_line(map_name) or strategy_line("meta", rushes=False)
    players = [LinePlayer(line, gd=gd), ScriptedPlayer(load_strategy("meta"), gd=gd)]
    cfg = MatchConfig(map_name=map_name, loadouts=tuple(Loadout(tuple(p.cfg.towers)) for p in players), seed=1,
                      max_round=max(ROUNDS) + 1, core="cpp_full")
    r = Rollout(new_state(cfg, gd), gd, copy=False, require_native=True)
    slots = [PlayerSlot(p, decision_period_ticks=6) for p in players]
    st = r.state
    for i, s in enumerate(slots):
        s.player.reset(match_info(st, gd, i))
        s.next_decision_tick = max(s.next_decision_tick, st.tick)
        s.last_observed_tick = st.tick
    info = match_info(st, gd, 0)
    b = OpponentBelief(gd, 0, map_name=info.map_name, map_side=info.my_map_side)
    out = []
    want = list(ROUNDS)
    while not r.over and want:
        t = r.tick
        st = r.state
        if want and int(st.round.current) >= want[0] and b.last_tick > 0:
            out.append((want.pop(0), copy.deepcopy(b), float(st.players[1].cash)))
        for i, s in enumerate(slots):
            if t < s.next_decision_tick:
                continue
            obs = build_observation(st, gd, i, st.config.visibility[i], s.last_observed_tick)
            s.last_observed_tick = t
            if i == 0:
                b.update(obs)
            for a in s.player.act(obs) or ():
                r.submit(i, a, at_tick=t)
            s.next_decision_tick = t + max(1, s.decision_period_ticks)
        r.step(max(1, min(s.next_decision_tick for s in slots) - t))
    assert len(out) == len(ROUNDS)
    _SNAPS[map_name] = out
    return out


# ------------------------------------------------------------------------------------------------------------------
# configuration
# ------------------------------------------------------------------------------------------------------------------

def test_presets_and_config_defaults():
    d = load_bounds()
    assert set(PRESETS) <= set(d["presets"]) and d["default_preset"] == "lenient"
    assert load_bounds() is d  # loaded once
    on_disk = json.loads(Path(BOUNDS_PATH).read_text(encoding="utf-8"))
    assert on_disk["presets"].keys() == d["presets"].keys()
    lenient = OpponentCashModel.preset("lenient")
    assert lenient.name == "lenient" and lenient.mode == "estimate" and lenient.horizon_rounds == 0
    assert lenient.slack_frac == pytest.approx(0.15) and lenient.sends_seen_lower and lenient.powers == "certain"
    assert lenient.eco_send_min_ratio == 0.035
    assert lenient.banking and (lenient.bank_k, lenient.bank_k_full, lenient.bank_min_round) == (2.0, 6.0, 6)
    assert not OpponentCashModel.preset("worst_case").banking and not OpponentCashModel.preset("exact_now").banking
    with pytest.raises(ValueError):
        lenient.with_(bank_k_full=1.0)
    assert OpponentCashModel.preset() == lenient
    wc = OpponentCashModel.preset("worst_case")
    assert wc.mode == "bound" and wc.horizon_rounds == 2 and wc.reserve_cap_rounds is None
    assert OpponentCashModel.preset("exact_now").mode == "now"
    with pytest.raises(KeyError):
        OpponentCashModel.preset("nope")
    # tuning overrides in the preset name (SearchConfig.cash_bound / EvalConfig.cash_preset)
    from bloonsim.decision.bounds import model_for

    tuned = model_for("lenient:slack_frac=0.3:reserve_cap_rounds=none:sends_seen_lower=0")
    assert tuned.slack_frac == pytest.approx(0.3) and tuned.reserve_cap_rounds is None
    assert not tuned.sends_seen_lower and tuned.name.startswith("lenient:") and tuned.bank_frac == lenient.bank_frac
    with pytest.raises(KeyError):
        model_for("lenient:nope=1")
    # SearchConfig: the default is lenient with the per-round table; the legacy presets keep the old rules
    assert preset("default").cash_bound == "lenient" and preset("default").leak_tolerance_lives is None
    for name in ("worst_case",):
        assert preset(name).cash_bound == "worst_case" and preset(name).leak_tolerance_lives == ""
    from bloonsim.decision.planner import EvalConfig, eval_config_from_dict

    assert EvalConfig().cash_source == "model" and EvalConfig().cash_preset == "lenient"
    # an evaluation config recorded before the cash model keeps its meaning
    old = eval_config_from_dict({"bank_rounds": 0, "tolerance_frac": 0.1})
    assert old.cash_source == "belief" and old.leak_tolerance == "frac"


def test_leak_tolerance_table_and_live_finder_agree():
    assert [leak_tolerance(r, 150) for r in (2, 9, 10, 12, 13, 21, 22, 30)] == [35, 35, 15, 15, 5, 5, 0, 0]
    assert leak_tolerance(4, 20) == 19  # never a death
    cfg = preset("default")
    assert all(vuln_tolerance(cfg, r, 150) == leak_tolerance(r, 150) for r in range(1, 31))
    legacy = preset("worst_case")
    assert vuln_tolerance(legacy, 5, 150) == 15 and vuln_tolerance(legacy, 25, 150) == 15
    # a config string overrides the bounds.json table, through the same parser (config.leak_tolerance)
    over = cfg.with_(leak_tolerance_lives="0:25,10:10,13:4,22:0")
    assert [vuln_tolerance(over, r, 150) for r in (5, 10, 13, 22)] == [25, 10, 4, 0]
    assert leak_tolerance(5, 150, table="0:25,10:10") == 25
    from bloonsim.decision.planner import EvalConfig, _tolerance

    assert _tolerance(150, EvalConfig(), 8) == 35 and _tolerance(150, EvalConfig(), 22) == 0
    assert _tolerance(150, EvalConfig(leak_tolerance="frac"), 22) == 15


def test_from_priors_sets_the_parameters():
    """The real-match priors (game_data/datasets/real_matches/priors.json when built with the bank-up columns, else
    a synthetic group with the documented shape) fill rush_income_mult (p75 of cash_before / income_before at the
    rush: what they HAD), bank_k (median payouts since the last eco send) and bank_frac (median banked share);
    nothing else is fitted (bounds.FITTED)."""
    from bloonsim.decision.bounds import FITTED
    from bloonsim.trace.dataset import default_dataset_dir
    from bloonsim.trace.dataset_tables import OpponentPriors

    path = default_dataset_dir() / "priors.json"
    pri = None
    if path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8"))
        # the first group with every fitted column (replay records before extractor version 3 had no cash_before,
        # so no cash_over_income / bank_rate: bloonsim.replay.record [cash])
        for g in sorted(raw["groups"]):
            rs0 = raw["groups"][g].get("rush_size") or {}
            if all(rs0.get(k) for k in ("bank_payouts", "cash_over_income", "bank_rate")):
                pri = OpponentPriors(raw["groups"][g], g)
                break
    if pri is None:
        q = lambda *v: {"p10": v[0], "p25": v[1], "p50": v[2], "p75": v[3], "p90": v[4], "mean": v[2], "n": 28}  # noqa: E731
        pri = OpponentPriors({"rush_size": {"cost_over_income": q(1.1, 1.6, 2.4, 3.5, 6.0), "cost_over_cash": None,
                                            "cash_over_income": q(1.4, 2.0, 3.1, 4.6, 7.5),
                                            "bank_payouts": q(1.0, 2.0, 3.0, 5.0, 9.0),
                                            "bank_rate": q(0.2, 0.4, 0.7, 0.9, 1.0)}}, "Assault/BoostsOnly")
    rs = pri.data["rush_size"]
    base = OpponentCashModel.preset("lenient")
    m = OpponentCashModel.from_priors(pri)
    assert m.rush_income_mult == pytest.approx(round(rs["cash_over_income"]["p75"], 3))
    assert m.bank_k == pytest.approx(max(1.0, round(rs["bank_payouts"]["p50"], 1)))
    assert m.bank_k_full > m.bank_k
    assert m.bank_frac == pytest.approx(round(min(1.0, max(0.1, rs["bank_rate"]["p50"])), 3))
    assert m.name == "lenient+priors"
    # [pro-priors 2026-10-31] the quantile is a fit option: p90 for a bound that covers more of pro play
    m90 = OpponentCashModel.from_priors(pri, quantile="p90")
    assert m90.rush_income_mult == pytest.approx(round(rs["cash_over_income"]["p90"], 3))
    assert m90.rush_income_mult >= m.rush_income_mult and (m90.bank_k, m90.bank_frac) == (m.bank_k, m.bank_frac)
    changed = {k for k in base.to_dict() if getattr(m, k) != getattr(base, k)}
    assert changed <= set(FITTED), changed  # slack_frac, income_pos, ... are never "fitted"
    # an older priors.json (cost_over_income only) fits nothing: cost / income is truncated by the rush definition
    old = {"rush_size": {"cost_over_income": rs["cost_over_income"]}}
    assert OpponentCashModel.from_priors(old) == base
    assert OpponentCashModel.from_priors({"rush_size": {}}) == base


def test_bank_up_extraction_from_match_records():
    """dataset_tables.rush_events adds payouts_since_eco_send / bank_rate from the record's sends, and build_priors
    turns them (and cash_before / income_before) into the rush_size statistics from_priors reads."""
    from bloonsim.trace import dataset_tables as dt

    def send(t, bloonset, bloon, cost, eco, cash, inc=300.0):
        return {"tick": t, "p": 0, "r": 9, "dt": 0, "bloonset": bloonset, "bloon": bloon, "camo": False,
                "regen": False, "cost": cost, "eco": eco, "cash_before": cash, "income_before": inc,
                "head": t + 10, "arrive": t + 1, "end": t + 40}

    eco = [send(1000 + 360 * k, "GreenGroup1", "Green", 60.0, 2.4, 300.0) for k in range(3)]
    zebra = [send(1000 + 360 * 2 + 360 * 4 + 20 * k, "ZebraGroup1", "Zebra", 220.0, 6.0, 1400.0 - 220 * k)
             for k in range(6)]  # a rush four payouts after the last eco send; zebra groups are not eco sends
    rec = {"match_id": "m", "map": "park", "mode": "Assault", "ruleset": "BoostsOnly", "kind": "private",
           "ticks": [0, 9000], "actions": [], "sends": eco + zebra, "lives": {"0": [[0, 150]], "1": [[0, 150]]}}
    ev = dt.rush_events(rec)
    assert len(ev) == 1 and ev[0]["family"] == "BWZ"
    assert ev[0]["payouts_since_eco_send"] == 4
    # cash 1400 at the rush, 300 - 60 = 240 left after the last eco send: (1400 - 240) / (300 x 4)
    assert ev[0]["bank_rate"] == pytest.approx((1400.0 - 240.0) / 1200.0)
    assert dt.params()["eco_send_min_ratio"] == dt.ECO_SEND_MIN_RATIO == \
           OpponentCashModel.preset("lenient").eco_send_min_ratio


# ------------------------------------------------------------------------------------------------------------------
# [pro-priors] the leave-one-match-out fit (dataset_tables.loo_fit, bounds fit --loo; pro-data design section 4.2)
# ------------------------------------------------------------------------------------------------------------------

def _q(*v):
    return {"p10": v[0], "p25": v[1], "p50": v[2], "p75": v[3], "p90": v[4], "mean": v[2], "n": 28}


#: the synthetic priors group of test_from_priors_sets_the_parameters: rush_income_mult 4.6, bank_k 3.0, bank_frac 0.7
SYNTH_GROUP = {"rush_size": {"cost_over_income": _q(1.1, 1.6, 2.4, 3.5, 6.0), "cost_over_cash": None,
                             "cash_over_income": _q(1.4, 2.0, 3.1, 4.6, 7.5),
                             "bank_payouts": _q(1.0, 2.0, 3.0, 5.0, 9.0),
                             "bank_rate": _q(0.2, 0.4, 0.7, 0.9, 1.0)}}


def _loo_record(mid, rush_cash, eco_cash=300.0, *, mode="Assault", ruleset="FreePowerups_BoostsOnly", inc=300.0,
                room="ZOMG Superdome"):
    """One human match (every key build_tables / build_priors read): player 0 sends three GreenGroup1 eco sends
    (cash ``eco_cash`` before each) one payout apart from tick 1000, then four payouts after the last one a 6-send
    ZebraGroup1 rush (1320 dollars) holding ``rush_cash`` at its first send, income ``inc`` throughout; both
    players ranked, played in ``room`` (the pro filters keep them)."""
    def send(t, r, bloonset, bloon, cost, eco, cash):
        return {"tick": t, "p": 0, "r": r, "dt": t - 360 * r, "bloonset": bloonset, "bloon": bloon, "count": 6,
                "interval": 0.1, "camo": False, "regen": False, "cost": cost, "eco": eco, "cash_before": cash,
                "income_before": inc, "head": t + 10, "arrive": t + 1, "end": t + 40, "queue_pos": 0, "wave_id": t}

    eco = [send(1000 + 360 * k, 2, "GreenGroup1", "Green", 60.0, 2.4, eco_cash) for k in range(3)]
    t0 = 1000 + 360 * 2 + 360 * 4
    rush = [send(t0 + 20 * k, 4, "ZebraGroup1", "Zebra", 220.0, 6.0, rush_cash - 220.0 * k) for k in range(6)]
    st = {str(p): {str(r): {"tick": 360 * r, "cash": 500.0, "income": inc, "lives": 150, "board_spent": 0,
                            "towers": 0, "farms": 0} for r in (1, 2, 3, 4)} for p in (0, 1)}
    return {"match_id": mid, "kind": "private", "map": "park", "sides": ["left", "right"], "mode": mode,
            "ruleset": ruleset, "rules": [], "ticks": [0, 9000], "room": {"name": room, "icon": ""} if room else None,
            "players": [{"slot": s, "side": side, "towers": [], "powers": [], "rank": 5 + s, "name": f"p{s}"}
                        for s, side in ((0, "left"), (1, "right"))],
            "rounds": [{"round": r, "start": [360 * r, 360 * r]} for r in (1, 2, 3, 4)],
            "series": {"0": [], "1": []}, "round_state": st, "lives": {"0": [[0, 150]], "1": [[0, 150]]},
            "actions": [], "sends": eco + rush, "counts": {"0": {}, "1": {}},
            "result": {"final_lives": [150, 150], "final_round": 4, "winner": None, "ended": "trace_end",
                       "leader": 0}}


def test_loo_fit_scores_a_hand_built_fold_against_the_synthetic_priors():
    """Every fold fitted on the synthetic group (rush_income_mult 4.6, bank_k 3, bank_frac 0.7; lenient slack 0.15):
    a rush is covered when its cash <= 4.6 x 300 x 1.15 = 1587; its bank-up is predicted when 4 payouts >= 3 come
    with a banked share >= 0.35. Held out: cash 1400 (covered; banked (1400 - 240) / 1200), 2000 (not covered;
    banked 1.47), 900 after eco sends holding 1000 (covered; banked (900 - 940) / 1200 < 0.35: not predicted)."""
    from bloonsim.trace.dataset_tables import loo_fit

    recs = [_loo_record("a", 1400.0), _loo_record("b", 2000.0), _loo_record("c", 900.0, eco_cash=1000.0),
            _loo_record("x", 1400.0, mode="Arena", ruleset="Default")]  # another group: never a fold
    seen = []

    def priors_of(train):
        seen.append(sorted(r["match_id"] for r in train))
        return SYNTH_GROUP

    res = loo_fit(recs, priors_of=priors_of)
    assert res["group"] == "Assault/FreePowerups_BoostsOnly" and res["matches"] == 3
    assert seen == [["b", "c"], ["a", "c"], ["a", "b"], ["a", "b", "c"]]  # one fold per match, then the full fit
    assert [f["match_id"] for f in res["folds"]] == ["a", "b", "c"]
    assert [(f["rushes"], f["covered"], f["bank_scored"], f["bank_predicted"]) for f in res["folds"]] == \
           [(1, 1, 1, 1), (1, 0, 1, 1), (1, 1, 1, 0)]
    assert res["rushes"] == 3 and res["covered"] == 2 and res["coverage"] == pytest.approx(2.0 / 3.0)
    assert res["bank_prediction"] == pytest.approx(2.0 / 3.0) and res["slack_frac"] == pytest.approx(0.15)
    for f in res["folds"] + [{"params": res["fit"]}]:
        assert f["params"] == {"rush_income_mult": 4.6, "bank_k": 3.0, "bank_k_full": 6.0, "bank_frac": 0.7}
    assert res["spread"] == {"rush_income_mult": 0.0, "bank_k": 0.0, "bank_k_full": 0.0, "bank_frac": 0.0}
    from bloonsim.decision.bounds import loo_verdict

    assert loo_verdict(res) == ["coverage 0.667 < 0.850"]
    assert loo_verdict(res, min_coverage=0.6) == []
    # a fold without training priors keeps the base model (and is left out of the spread)
    lone = loo_fit(recs[:1], priors_of=lambda train: SYNTH_GROUP if train else None)
    assert not lone["folds"][0]["trained"] and lone["folds"][0]["params"]["rush_income_mult"] == 4.0
    assert lone["spread"]["rush_income_mult"] is None
    assert "spread unknown" in " ".join(loo_verdict(lone))


def test_loo_fit_end_to_end_through_the_tables():
    """The default fold: build_tables / build_priors on the other matches. Cash over income at the rushes 4.667,
    6.667, 3.0: each fold's rush_income_mult is numpy's p75 of the other two (5.75, 4.25, 6.167), so the 2000-dollar
    rush is not covered by 4.25 x 300 x 1.15 = 1466; the fold spread (6.167 - 4.25) / 5.75 = 0.333 refuses --write."""
    from bloonsim.decision.bounds import loo_verdict
    from bloonsim.trace.dataset_tables import loo_fit

    recs = [_loo_record("a", 1400.0), _loo_record("b", 2000.0), _loo_record("c", 900.0, eco_cash=1000.0)]
    res = loo_fit(recs)
    assert [f["params"]["rush_income_mult"] for f in res["folds"]] == [5.75, 4.25, 6.167]
    assert [f["covered"] for f in res["folds"]] == [1, 0, 1] and all(f["train_rushes"] == 2 for f in res["folds"])
    assert res["spread"]["rush_income_mult"] == pytest.approx((6.167 - 4.25) / 5.75)
    assert res["fit"]["rush_income_mult"] == pytest.approx(round(4.667 + 0.5 * (6.667 - 4.667), 3), abs=1e-3)
    assert loo_verdict(res) == ["coverage 0.667 < 0.850", "rush_income_mult spread 0.333 > 0.200"]
    assert loo_fit(recs) == res  # deterministic


def test_bounds_fit_loo_cli_refuses_and_writes(tmp_path, monkeypatch, capsys):
    """``bounds fit --loo`` prints the table; ``--write`` refuses an Arena group and a fit below the thresholds
    (exit 2, bounds.json untouched) and writes a passing Assault / Boosts Only fit with the thresholds in
    fit.source."""
    import bloonsim.decision.bounds as bd
    from bloonsim.trace import dataset as DS

    def dataset(name, recs):
        d = tmp_path / name
        d.mkdir()
        (d / DS.MATCHES).write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
        return str(d)

    target = tmp_path / "bounds.json"
    target.write_text(Path(BOUNDS_PATH).read_text(encoding="utf-8"), encoding="utf-8")
    before = target.read_text(encoding="utf-8")
    monkeypatch.setattr(bd, "BOUNDS_PATH", target)
    bad = dataset("bad", [_loo_record("a", 1400.0), _loo_record("b", 2000.0), _loo_record("c", 900.0)])
    assert bd._main(["fit", "--loo", "--dataset", bad]) == 0
    out = capsys.readouterr().out
    assert "held-out" in out and "coverage 0.667" in out and "loo verdict: refused" in out
    assert bd._main(["fit", "--write", "--dataset", bad]) == 2
    assert "refusing --write: coverage 0.667 < 0.850" in capsys.readouterr().out
    arena = dataset("arena", [_loo_record(m, c, mode="Arena", ruleset="Default")
                              for m, c in (("a", 1400.0), ("b", 1450.0), ("c", 1500.0))])
    assert bd._main(["fit", "--write", "--dataset", arena]) == 2
    assert "not an Assault / Boosts Only group" in capsys.readouterr().out
    assert target.read_text(encoding="utf-8") == before
    good = dataset("good", [_loo_record(m, c) for m, c in (("a", 1400.0), ("b", 1450.0), ("c", 1500.0))])
    assert bd._main(["fit", "--write", "--dataset", good, "--max-spread", "0.25"]) == 0
    d = json.loads(target.read_text(encoding="utf-8"))
    assert d["presets"]["lenient"]["rush_income_mult"] == pytest.approx(round(4.6667 + 0.75 * 0.3333, 3), abs=1e-3)
    assert "leave-one-match-out coverage 1.000 (min 0.85)" in d["fit"]["source"] and "(max 0.25)" in d["fit"]["source"]
    assert "(pro arena rooms)" in d["fit"]["source"]
    # [pro-rooms] the fit reads pro-room matches only: a Ceramic-room / roomless dataset has no fold unless
    # --all-rooms is given
    capsys.readouterr()
    low = dataset("low", [_loo_record("a", 1400.0, room="Ceramic Crucible"), _loo_record("b", 1450.0, room=None),
                          _loo_record("c", 1500.0)])
    assert bd._main(["fit", "--loo", "--dataset", low]) == 0
    assert ": 1 matches," in capsys.readouterr().out
    assert bd._main(["fit", "--loo", "--all-rooms", "--dataset", low]) == 0
    assert ": 3 matches," in capsys.readouterr().out
    bd.clear_cache()
    assert bd.writable_group("Assault/FreePowerups_BoostsOnly") and bd.writable_group("Assault/BoostsOnly")
    assert not bd.writable_group("Arena/Default") and not bd.writable_group("Assault/Default")


# ------------------------------------------------------------------------------------------------------------------
# the estimate on played boards
# ------------------------------------------------------------------------------------------------------------------

@pytest.mark.needs_game_data
def test_lenient_inside_the_interval_and_below_the_worst_case(gd):
    _native()
    lenient = OpponentCashModel.preset("lenient")
    wc = OpponentCashModel.preset("worst_case")
    for rnd, b, true in snapshots(gd):
        c = b.cash()
        e = lenient.estimate(b)
        assert e.preset == "lenient" and e.tick == b.last_tick
        assert c.lo - 1e-6 <= e.cash <= c.hi + 1e-6, (rnd, e.describe(), c)
        w = wc.estimate(b)
        assert w.preset == "worst_case" and e.cash <= w.cash + 1e-6
        for ahead in (1, 2, 4):
            ea, wa = lenient.estimate_at_round(b, rnd + ahead), wc.estimate_at_round(b, rnd + ahead)
            assert c.lo - 1e-6 <= ea.cash <= wa.cash + 1e-6, (rnd, ahead, ea.describe(), wa.cash)
            assert ea.hi == pytest.approx(wa.cash) and ea.tick > b.last_tick
        print(f"r{rnd}: true {true:.0f} | lenient {e.describe()} | worst {w.cash:.0f} | "
              f"+2 rounds lenient {lenient.estimate_at_round(b, rnd + 2).cash:.0f} "
              f"worst {wc.estimate_at_round(b, rnd + 2).cash:.0f}")


@pytest.mark.needs_game_data
def test_worst_case_reproduces_the_old_numbers(gd):
    """worst_case = planner._belief_bound / checkpoints.opponent_bound_at exactly; exact_now = the cash upper bound
    now; the live worst case = cash_hi with the SearchConfig margins; the reserve schedule without a model is the
    worst case."""
    _native()
    from bloonsim.decision.checkpoints import BotPlan, reserve_schedule
    from bloonsim.decision.planner import _belief_bound

    wc = OpponentCashModel.preset("worst_case")
    now = OpponentCashModel.preset("exact_now")
    cfg = preset("worst_case")
    for rnd, b, _ in snapshots(gd):
        cur = max(int(b.round), 0)
        for target in (cur, cur + 1, cur + 2):
            assert wc.estimate_at_round(b, target).cash == _belief_bound(b, gd, target)
        assert now.estimate_at_round(b, cur + 2).cash == b.cash().hi
        assert live_cash(b, cfg) == b.cash_hi(cfg.opp_cash_margin, cfg.opp_cash_abs)
        plan = BotPlan(cash=0.0, income=0.0)
        old = reserve_schedule(b, plan, horizon_rounds=6, max_checkpoints=6)
        new = reserve_schedule(b, plan, horizon_rounds=6, max_checkpoints=6, cash_model=wc)
        assert [(c.round, c.opp_cash_hi, c.opp_income_hi) for c in old] == \
               [(c.round, c.opp_cash_hi, c.opp_income_hi) for c in new]
        low = reserve_schedule(b, plan, horizon_rounds=6, max_checkpoints=6,
                               cash_model=OpponentCashModel.preset("lenient"))
        assert all(c.cash_model == "lenient" for c in low)
        hi_by_round = {c.round: c.opp_cash_hi for c in old}
        assert all(c.opp_cash_hi <= hi_by_round.get(c.round, float("inf")) + 1e-6 for c in low)


@pytest.mark.needs_game_data
def test_regime_keys_the_kill_gate_and_the_threat_skip(gd):
    """The regime (without its payout count) is part of the kill gate's and the threat skip's signatures: a switch
    to "banking" drops the gate's "not a kill" verdicts and makes the vulnerability check due."""
    _native()
    from types import SimpleNamespace

    from bloonsim.decision.bounds import live_regime
    from bloonsim.decision.player import SearchPlayer

    _, b, _ = snapshots(gd)[2]  # round 13
    eco = SimpleNamespace(model=b, scfg=preset("default"))
    bank = SimpleNamespace(model=b, scfg=preset("default").with_(
        cash_bound="lenient:bank_k=0:bank_k_full=0.01:bank_min_round=0"))
    worst = SimpleNamespace(model=b, scfg=preset("worst_case"))
    assert SearchPlayer._regime_kind(bank) == "banking" and live_regime(b, bank.scfg).startswith("banking:")
    assert SearchPlayer._regime_kind(worst) == "bound" and SearchPlayer._regime_kind(eco) in ("eco", "banking")
    assert SearchPlayer._regime_kind(SimpleNamespace(model=None, scfg=preset("default"))) == "bound"


@pytest.mark.needs_game_data
def test_planner_worst_case_preset_equals_the_old_belief_bound(gd):
    """A planner trajectory with cash_source="model", cash_preset="worst_case" judges every checkpoint against the
    same cash as cash_source="belief", bank_rounds=2 (the old default) and reaches the same verdicts."""
    _native()
    from bloonsim.decision.lines import strategy_line
    from bloonsim.decision.planner import EvalConfig, play_trajectory

    base = EvalConfig(checkpoints=(4, 8), probes=(8,), kinds=("adversary",), max_round=9, respect_reserve=False)
    line = strategy_line("meta", rushes=False)
    old = play_trajectory(line, "park", "adversary", base.with_(cash_source="belief", bank_rounds=2), gd)
    new = play_trajectory(line, "park", "adversary", base.with_(cash_source="model", cash_preset="worst_case"), gd)
    assert [(c.round, c.cash_bound, c.held, c.worst, c.worst_lost) for c in old.checkpoints] == \
           [(c.round, c.cash_bound, c.held, c.worst, c.worst_lost) for c in new.checkpoints]
    assert all(c.cash_preset == "worst_case" for c in new.checkpoints)
    len_ = play_trajectory(line, "park", "adversary", base, gd)  # the default: lenient, judged at the checkpoint
    assert all(c.cash_preset == "lenient" for c in len_.checkpoints)
    assert all(a.cash_bound <= b.cash_bound + 1e-6 for a, b in zip(len_.checkpoints, old.checkpoints))


@pytest.mark.needs_game_data
@pytest.mark.parametrize("cash_preset", ["lenient", "worst_case"])
def test_planner_gate_runs_under_both_presets(gd, cash_preset):
    """``planner.gate(..., cash_preset=)`` re-checks the stored line under either preset (small budget: two early
    checkpoints, the adversary trajectory; another preset than the recorded one is a report, not a regression)."""
    _native()
    from bloonsim.decision.planner import EvalConfig, gate

    small = EvalConfig(checkpoints=(4, 8), probes=(8,), kinds=("adversary",), max_round=9, respect_reserve=False)
    evs = gate(["park"], ecfg=small, cash_preset=cash_preset, workers=0, gd=gd)
    cps = evs["park"].checkpoints
    assert [c.round for c in cps] == [4, 8] and all(c.cash_preset == cash_preset for c in cps)


# ------------------------------------------------------------------------------------------------------------------
# the reserve cap
# ------------------------------------------------------------------------------------------------------------------

def test_reserve_at_is_capped_by_the_model():
    from bloonsim.decision.checkpoints import Checkpoint, reserve_at

    cp = Checkpoint(round=13, tick=50_000, earliest_tick=40_000, reasons=("unlock:x",), opp_cash_hi=5000.0,
                    opp_income_hi=600.0, rush=None, held=False, needs=3, reserve=4000.0, buy_by_tick=40_000,
                    plan_cost=5000.0, round_payouts=7.0)
    pays = list(range(0, 100_000, 360))
    tick = 40_000 - 360 * 3 - 1  # 3 payouts before the deadline
    n = sum(1 for p in pays if tick <= p < 40_000)
    assert reserve_at([cp], tick, 200.0, pays) == pytest.approx(4000.0 - 200.0 * n)  # no model: uncapped
    lenient = OpponentCashModel.preset("lenient")
    cap = min(0.5 * 5000.0, 1.0 * 200.0 * 7.0)
    assert reserve_at([cp], tick, 200.0, pays, cash_model=lenient) == pytest.approx(cap - 200.0 * n)
    assert reserve_at([cp], tick, 200.0, pays, cash_model=OpponentCashModel.preset("worst_case")) == \
           pytest.approx(4000.0 - 200.0 * n)


@pytest.mark.needs_game_data
def test_capped_reserve_never_freezes_eco_for_more_than_a_round(gd):
    """The meta line with R(t) (checkpoint reserve) against the eco-greedy opponent to round 16: with the lenient
    model eco is never held below the reserve for longer than one round; the worst case holds it far longer."""
    _native()
    from bloonsim.decision.lines import LinePlayer, eco_greedy_line, strategy_line
    from bloonsim.decision.planner import EvalConfig, line_player
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    def run(cash_preset):
        ecfg = EvalConfig(cash_source="model", cash_preset=cash_preset, respect_reserve=True)
        p = line_player(strategy_line("meta", rushes=False), ecfg, gd)
        rec: list[tuple[int, int, float, float]] = []
        orig = p._checkpoint_reserve

        def spy(obs):
            r = orig(obs)
            rec.append((obs.tick, obs.round, float(obs.me.cash or 0.0), r))
            return r

        p._checkpoint_reserve = spy
        other = LinePlayer(eco_greedy_line(), gd=gd)
        cfg = MatchConfig(map_name="park", seed=1, max_round=16, core="cpp_full",
                          loadouts=(Loadout(tuple(p.cfg.towers)), Loadout(tuple(other.cfg.towers))))
        m = Match.new(cfg, gd)
        p.bind_match(m, 0)
        slots = (PlayerSlot(p, 6), PlayerSlot(other, 6))
        start_players(m, slots)
        while m.result is None:
            drive(m, slots, 600)
        starts: dict[int, int] = {}
        for t, rnd, _, _ in rec:
            starts.setdefault(rnd, t)
        rounds = sorted(starts)
        longest_round = max(b - a for a, b in zip([starts[r] for r in rounds], [starts[r] for r in rounds[1:]]))
        frozen, run0, best = False, 0, 0
        for t, _, cash, r in rec:
            f = r > 0 and cash <= r
            if f and not frozen:
                run0 = t
            if f:
                best = max(best, t - run0)
            frozen = f
        return best, longest_round, float(m.state.players[0].income)

    lenient, round_len, inc_l = run("lenient")
    worst, _, inc_w = run("worst_case")
    print(f"longest eco freeze: lenient {lenient} ticks, worst case {worst} ticks (longest round {round_len}); "
          f"income at the end {inc_l:.0f} vs {inc_w:.0f}")
    assert lenient <= round_len
    assert inc_l >= inc_w


# ------------------------------------------------------------------------------------------------------------------
# the eco rule, the banking regime and the measurement side (DESIGN 9.1)
# ------------------------------------------------------------------------------------------------------------------

class _CashProbe:
    """Plays meta as player 0 and feeds an OpponentBelief with every Observation; every ``sample`` ticks records
    (tick, round, true cash, true income, belief cash, lenient estimate, lenient-without-banking estimate)."""

    name = "probe"

    def __init__(self, gd, ref, sample=6, extra=None):
        from bloonsim.decision.arena import make_player

        self.inner, self.gd, self.ref, self.sample, self.extra = make_player("meta", gd), gd, ref, sample, extra
        self.rows: list[tuple] = []
        self.lenient = OpponentCashModel.preset("lenient")
        self.flat = self.lenient.with_(banking=False)

    def reset(self, info):
        from bloonsim.decision.belief import OpponentBelief

        self.inner.reset(info)
        self.b = OpponentBelief(self.gd, info.player, map_name=info.map_name, map_side=info.my_map_side)

    def act(self, obs):
        self.b.update(obs)
        if obs.tick % self.sample == 0:
            p = self.ref[0].state.players[1]
            self.rows.append((obs.tick, int(obs.round), float(p.cash), float(p.income), self.b.cash(),
                              self.lenient.estimate(self.b), self.flat.estimate(self.b)))
            if self.extra is not None:
                self.extra(self, obs)
        return self.inner.act(obs)


def _cash_match(gd, opp, max_round, *, period=1, visibility=None, sample=6, extra=None):
    from bloonsim.decision.arena import loadout_towers
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    ref = [None]
    me = _CashProbe(gd, ref, sample=sample, extra=extra)
    kw = {} if visibility is None else {"visibility": visibility}
    cfg = MatchConfig(map_name="park", seed=1, max_round=max_round, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(me.inner)), Loadout(loadout_towers(opp))), **kw)
    m = Match.new(cfg, gd)
    ref[0] = m
    slots = (PlayerSlot(player=me, decision_period_ticks=period), PlayerSlot(player=opp, decision_period_ticks=6))
    start_players(m, slots)
    while m.result is None:
        drive(m, slots, 600)
    return m, me


def _old_eco_cap(b, income):
    """The rule before 2026-10-19 (review 4.1): any certain wave with positive eco caps the cash."""
    last = None
    for w in b.sends.waves:
        if w.certain and w.candidates and w.eco_hi > 0 and (last is None or w.buy_lo >= last.buy_lo):
            last = w
    return None if last is None else max(0.0, income) * (b._payouts_between(int(last.buy_lo), int(b.last_tick)) + 1)


@pytest.mark.needs_game_data
def test_rush_mid_eco_is_not_an_eco_send(gd):
    """A planted rush of eco-ratio sets (24 GreenGroup1, eco 0.04 per dollar, banked from round 8) in the middle of
    meta's send eco: the belief marks it as bank spending (the RushDetector cluster after bank_k payouts without an
    eco send), the eco cap keeps its anchor on the last real eco send, the rush's price comes off the interval's
    upper bound, and the estimate is never pulled down to "one payout" as the old rule (any wave with positive eco)
    did."""
    _native()
    from dataclasses import replace

    from bloonsim.players.scripted import Rush, RushSend, ScriptedPlayer, load_strategy

    cfg = load_strategy("meta")
    planted = Rush(round=9, name="planted", save_from_round=8, delay_s=1.0, min_cash=1440.0, max_wait_s=30.0,
                   window_s=15.0, sends=(RushSend("GreenGroup1", count=24),))
    opp = ScriptedPlayer(replace(cfg, rushes=(planted,)), gd=gd)
    seen: list[tuple] = []

    def extra(probe, obs):
        b = probe.b
        e = probe.flat.estimate(b)
        c = b.cash()
        i = dict(e.parts)["income"]
        old = _old_eco_cap(b, i)
        cap = min(c.hi, dict(e.parts).get("rush_cap", c.hi), old if old is not None else c.hi)
        old_est = max(c.lo, min(c.hi, max(cap, c.lo) * 1.15))  # the lenient estimate under the old rule
        seen.append((obs.tick, c.hi, e.cash, old, dict(e.parts).get("eco_cap"), old_est,
                     float(probe.ref[0].state.players[1].cash), i))

    m, probe = _cash_match(gd, opp, 11, extra=extra)
    evs = m.state.events.events
    r9 = min(e.tick for e in evs if e.kind.value == "round_started" and int(e.data.get("round", -1)) == 9)
    greens = [e for e in evs if e.kind.value == "send_purchased" and e.player == 1
              and e.data["bloonset"] == "GreenGroup1" and e.tick >= r9]  # eco pauses while the rush saves
    groups: list[list] = []
    for e in greens:  # the planted rush: the first burst of GreenGroup1 purchases after the save started
        if groups and e.tick - groups[-1][-1].tick <= 360:  # the queue (5 slots) paces the purchases
            groups[-1].append(e)
        else:
            groups.append([e])
    buys = groups[0]
    price = sum(float(e.data["cost"]) for e in buys)
    assert len(buys) >= 20, len(buys)
    t0, t1 = min(e.tick for e in buys), max(e.tick for e in buys)
    anchor, wins = probe.b.eco_rule()
    assert any(a <= t1 + 600 and b >= t0 for a, b, _ in wins), (wins, t0, t1)  # the rush spent a bank
    during = [r for r in seen if t0 <= r[0] <= t1 + 3 * 360]
    assert during
    for tick, hi, est, old, new_cap, old_est, true, inc in during:
        # the rush waves are not eco anchors: the new cap is never below the old one, the estimate never below
        # the old rule's, and never above the interval (whose upper bound the rush's price came off)
        assert new_cap is None or old is None or new_cap >= old - 1e-6, (tick, new_cap, old)
        assert old_est - 1e-6 <= est <= hi + 1e-6
    gap = max(during, key=lambda r: r[2] - r[5])
    assert gap[2] - gap[5] >= 0.5 * gap[7], gap  # mid-rush the old rule cut the estimate by over half a payout
    # the price comes off the interval's upper bound (cash_hi - rush price): hi across the rush grew by less than
    # the income credited minus the price
    before = [r for r in probe.rows if r[0] <= t0 - 6][-1]
    end = [r for r in probe.rows if r[0] >= t1 + 60][0]
    pays = probe.b._payouts_between(before[0], end[0])
    inc_hi = 1.5 * max(r[3] for r in probe.rows if before[0] <= r[0] <= end[0])  # the belief's income hi, loosely
    assert end[4].hi - before[4].hi <= -price + inc_hi * (pays + 1) + 1e-6, (before[4], end[4], price, pays)
    print(f"planted rush ${price:.0f} t{t0}-{t1}; bank spending {wins}; largest difference at t{gap[0]}: true "
          f"{gap[6]:.0f}, estimate {gap[2]:.0f} (eco cap {gap[4] or 0:.0f}), old rule {gap[5]:.0f} (eco cap "
          f"{gap[3] or 0:.0f}), interval hi {gap[1]:.0f}")


@pytest.mark.needs_game_data
def test_banking_regime_tracks_a_banker(gd):
    """checkpoint_banker stops eco at round 9 and banks for round 13 and for a ZOMG + BFB push at round 22: the
    banking regime takes the estimate to the worst case (the interval's upper bound, which holds the true cash),
    while the lenient model alone stays at its rush cap far below the true cash."""
    _native()
    from bloonsim.decision.arena import make_player

    m, probe = _cash_match(gd, make_player("checkpoint_banker", gd), 22, period=6, sample=60)
    rows = [r for r in probe.rows if r[1] >= 19]
    big = [r for r in rows if r[2] >= 3000.0]  # deep in the round-22 bank-up
    assert big, max(r[2] for r in rows)
    for tick, rnd, true, inc, c, e, f in big:
        assert e.regime.startswith("banking:"), (tick, e.describe())
        assert c.lo - 1e-6 <= true <= c.hi + 1e-6
        assert e.cash >= true - 1e-6, (tick, true, e.describe())  # tracks it from above, inside the interval
        assert e.cash <= c.hi + 1e-6
        assert f.cash < true, (tick, true, f.describe())  # the lenient-only model under-estimates the bank
    worst = max(big, key=lambda r: r[2])
    print(f"banker r{worst[1]} t{worst[0]}: true {worst[2]:.0f}, banking estimate {worst[5].cash:.0f} "
          f"({worst[5].regime}), lenient only {worst[6].cash:.0f}, interval [{worst[4].lo:.0f}, {worst[4].hi:.0f}]")


@pytest.mark.needs_game_data
def test_meta_stays_in_the_eco_regime(gd):
    """meta (with and without its banked all-outs) to round 16: the regime is "eco" on about 94 % of the decision
    ticks; the rest are real banks (meta holds 2-3.5 payouts of cash at rounds 12-13 and 16 even without its rushes,
    saving for upgrades), so the measured quantity is the false-positive rate: ticks flagged "banking" while the
    opponent holds less than bank_k payouts of cash are <= 5 % of all ticks (measured: 0.1 % and 0.3 %)."""
    _native()
    from bloonsim.decision.lines import LinePlayer, strategy_line
    from bloonsim.players.scripted import ScriptedPlayer, load_strategy

    k = OpponentCashModel.preset("lenient").bank_k

    def share(rows):
        return sum(1 for r in rows if r[5].regime == "eco") / len(rows)

    def false_pos(rows):
        return sum(1 for r in rows if r[5].regime != "eco" and r[2] < k * r[3]) / len(rows)

    _, plain = _cash_match(gd, LinePlayer(strategy_line("meta", rushes=False), gd=gd), 16, period=6)
    _, meta = _cash_match(gd, ScriptedPlayer(load_strategy("meta"), gd=gd), 16, period=6)
    print(f"eco regime share: meta without rushes {share(plain.rows):.3f} (false positives "
          f"{false_pos(plain.rows):.3f}), meta {share(meta.rows):.3f} (false positives {false_pos(meta.rows):.3f})")
    for probe in (plain, meta):
        assert share(probe.rows) >= 0.9
        assert false_pos(probe.rows) <= 0.05


@pytest.mark.needs_game_data
def test_measured_cash_is_the_primary_path(gd):
    """With the opponent's cash and income shown (VisibilityConfig EXACT for player 0: the live memory reader) the
    estimate now is the true cash (no rush cap, no eco cap, no slack), the source is "measured", and the
    behaviour prior still shapes the projection ahead; an aged value adds at most the income since its age."""
    _native()
    from bloonsim.decision.arena import make_player
    from bloonsim.match.config import VisibilityConfig, Visibility

    vis = (VisibilityConfig(opponent_cash=Visibility.EXACT, opponent_income=Visibility.EXACT), VisibilityConfig())
    aheads: list[tuple] = []

    def extra(probe, obs):
        if obs.tick % 600 == 0 and obs.round >= 4:
            aheads.append((obs.round, probe.lenient.estimate_at_round(probe.b, obs.round + 2),
                           OpponentCashModel.preset("worst_case").estimate_at_round(probe.b, obs.round + 2),
                           probe.b.cash().hi))

    m, probe = _cash_match(gd, make_player("checkpoint_banker", gd), 14, period=6, visibility=vis, extra=extra)
    for tick, rnd, true, inc, c, e, f in probe.rows:
        assert e.source == "measured" and c.lo == c.hi == pytest.approx(true), (tick, c, true)
        assert e.cash == pytest.approx(true), (tick, e.describe(), true)
        assert not any(k in dict(e.parts) for k in ("rush_cap", "eco_cap"))
    assert aheads
    for rnd, a, w, now in aheads:
        # the visible path projects the exact value with the full income (no bank fraction, no cap: DESIGN 9)
        assert now - 1e-6 <= a.cash <= w.cash + 1e-6 and a.source == "measured" and "projected" in dict(a.parts)
        assert a.regime == "exact" and "banked" not in dict(a.parts)
    # an aged value (the memory mirror updates every 2 s): + the income of the payouts in the age, lo 0. The age of
    # an unchanged value is capped at one net-tick period (a sync re-sends the same cash); the view latency adds
    from bloonsim.decision.belief import NET_SYNC_TICKS

    b = probe.b
    seen, inc = b.cash_seen, b.income().hi
    b.cash_seen_tick = b.last_tick - 400  # unchanged for over one payout period
    assert b.cash_age_ticks() == NET_SYNC_TICKS == 120
    b.latency_ticks = 400  # a mirror lag of 400 ticks (live: belief.latency_s)
    n = b._payouts_between(b.last_tick - 400 - NET_SYNC_TICKS, b.last_tick)
    assert n >= 1
    assert b.cash().hi == pytest.approx(seen + inc * n) and b.cash().lo == 0.0
    assert OpponentCashModel.preset("lenient").estimate(b).cash == pytest.approx(seen + inc * n)
    # the hidden-cash path on the same board: the interval estimate with its caps and slack
    hidden = [r for r in _cash_match(gd, make_player("checkpoint_banker", gd), 6, period=6)[1].rows]
    assert all(r[5].source == "interval" for r in hidden)
