"""Branch ``train-followups``: the decision side of the stage-3/4/5 follow-ups.

* ``plans.suffix`` (train-league's re-planned lines): a behaviour naming a plans directory makes ``SearchPlayer``'s
  Planner read its lines there (and builds the Planner on a preset with ``planner`` off); a copy of the packaged
  lines plays digest-equal to the packaged planner run, a copy with park's line changed plays the changed line;
  a missing directory is refused at construction.
* ``s2`` to the margin policy: ``NetPolicy`` accepts an ``s2/o1`` bundle (F2 = 214) exactly when the behaviour sets
  ``optype.features`` and refuses every mismatch; the planted optype behaviour with ``optype.features`` and an
  ``s2`` bundle scores through the margin arbiter in a headless self-play match, its rows are F2 wide with the
  posterior's tail, and the shard's meta says ``s2``.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures"
OPTYPE_FIXTURE = FIXTURES / "optype_test.json"


def _short_row() -> dict:
    rows = json.loads((FIXTURES / "actions_digests.json").read_text())
    return next(r for r in rows if r["p0"] == "search:default,defence=0")


def _copy_plans(dst: Path, change_park: bool = False) -> Path:
    from bloonsim.decision.lines import PLANS_DIR

    dst.mkdir(parents=True)
    for p in sorted(PLANS_DIR.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if change_park and p.stem == "park":
            d["name"] = "park_changed"
            d["build"][0]["tower"] = "MonkeyApprentice"  # the opening Bloonchipper becomes a wizard
        (dst / p.name).write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    return dst


def _play(gd, preset_text: str, overrides: dict, until_round: int = 4):
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.behaviour import behaviour_for
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    row = _short_row()
    scfg = preset(preset_text)
    p0 = SearchPlayer(scfg, gd=gd, behaviour=behaviour_for(scfg).with_params(overrides))
    p1 = make_player(row["p1"], gd)
    ps = [p0, p1]
    cfg = MatchConfig(map_name="park", seed=row["seed"], core="cpp_full",
                      loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
    m = Match.new(cfg, gd)
    p0.bind_match(m, 0)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
    start_players(m, slots)
    while m.result is None and m.state.round.current < until_round:
        drive(m, slots, 600)
    return m, p0


def test_no_suffix_builds_todays_planner():
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer

    assert SearchPlayer(preset("default")).line_planner is None
    p = SearchPlayer(preset("default,planner=1"))
    assert p.line_planner is not None and p.line_planner.plans_dir is None


def test_suffix_names_the_plans_dir_and_turns_the_planner_on(tmp_path):
    from bloonsim.decision.behaviour import load_behaviour
    from bloonsim.decision.config import preset
    from bloonsim.decision.lines import PLANS_DIR
    from bloonsim.decision.player import SearchPlayer

    d = _copy_plans(tmp_path / "plans_copy")
    b = load_behaviour("default").with_params({"plans.suffix": str(d)})
    p = SearchPlayer(preset("default"), behaviour=b)
    assert p.line_planner is not None and Path(p.line_planner.plans_dir) == d  # an absolute suffix as is
    rel = load_behaviour("default").with_params({"plans.suffix": "no_such_league_dir"})
    with pytest.raises(FileNotFoundError, match="no_such_league_dir"):
        SearchPlayer(preset("default"), behaviour=rel)
    assert not (PLANS_DIR / "no_such_league_dir").exists()


@pytest.mark.needs_game_data
def test_suffix_plays_the_lines_of_its_dir(gd, tmp_path):
    """Park to round 4 vs ``meta``: the packaged planner run (``planner=1``, no suffix), a suffix pointing at a copy
    of the packaged lines (on ``default``, planner off: the suffix turns it on) and a suffix pointing at a copy with
    park's opening step changed. The copy is digest-equal to the packaged run; the changed copy attaches the changed
    line and plays it (its first placement is the wizard)."""
    same = _copy_plans(tmp_path / "same")
    changed = _copy_plans(tmp_path / "changed", change_park=True)
    m0, p0 = _play(gd, "default,defence=0,planner=1", {})
    m1, p1 = _play(gd, "default,defence=0", {"plans.suffix": str(same)})
    m2, p2 = _play(gd, "default,defence=0", {"plans.suffix": str(changed)})
    assert p0.line_planner.source == p1.line_planner.source == p2.line_planner.source == "plan:park"
    assert p0._line.name == p1._line.name == "meta+park+g4" and p2._line.name == "park_changed"
    assert m1.digest() == m0.digest() and int(m1.tick) == int(m0.tick)
    assert list(p1.orders) == list(p0.orders)
    assert m2.digest() != m0.digest()

    def types(m):
        return sorted(t.type_name for t in m.observe(0).my_board.towers if getattr(t, "kind", "tower") == "tower")

    assert "Bloonchipper" in types(m0) and "Bloonchipper" not in types(m2), (types(m0), types(m2))
    assert types(m2).count("MonkeyApprentice") > types(m0).count("MonkeyApprentice")


# ------------------------------------------------------------------------------------------------------------------
# s2 to the margin policy
# ------------------------------------------------------------------------------------------------------------------

def _bundle_arrays(seed: int, features: str, f: int) -> dict[str, np.ndarray]:
    """A ``margin_v1`` bundle (``test_margin_policy._bundle_arrays``'s shapes) on ``features`` with state input
    ``f``."""
    from numpy.random import PCG64, Generator

    from bloonsim.decision.features import G
    from bloonsim.decision.nets import encode_spec

    rng = Generator(PCG64(seed))
    shapes = {"state": [(f, 256), (256, 128)], "option": [(G, 64)], "joint": [(192, 64), (64, 1)],
              "v_win": [(128, 64), (64, 1)], "v_lives": [(128, 64), (64, 1)]}
    out: dict[str, np.ndarray] = {}
    nets = {}
    for net, layers in shapes.items():
        for i, (a, b) in enumerate(layers):
            out[f"hold_value/{net}/l{i}.w"] = (rng.standard_normal((a, b)) / np.sqrt(a)).astype(np.float32)
            out[f"hold_value/{net}/l{i}.b"] = (rng.standard_normal(b) * 0.1).astype(np.float32)
        nets[net] = {"act": "relu", "out_act": "sigmoid" if net == "v_win" else None}
    out["hold_value/__spec__"] = encode_spec({"kind": "margin_v1", "nets": nets, "features": features,
                                              "trained": {}})
    return out


def _s2_arrays(seed: int = 7) -> dict[str, np.ndarray]:
    from bloonsim.decision.features import F2

    return _bundle_arrays(seed, "s2/o1", F2)


def _s1_arrays(seed: int = 7) -> dict[str, np.ndarray]:
    from bloonsim.decision.features import F

    return _bundle_arrays(seed, "s1/o1", F)


def _fn(arrays):
    from bloonsim.decision.behaviour import _fns_from_npz

    buf = io.BytesIO()
    np.savez(buf, **arrays)
    buf.seek(0)
    return _fns_from_npz(buf)[0]["hold_value"]


def _write(tmp_path: Path, name: str, *, features: bool, arrays) -> Path:
    from bloonsim.train.behaviours import write_behaviour

    return write_behaviour(name, base=str(OPTYPE_FIXTURE), out_dir=tmp_path, arrays=arrays,
                           overrides={"optype.features": features, "arbiter.kind": "margin",
                                      "arbiter.margin_mode": "act"},
                           doc="train-followups test: the planted optype behaviour with a margin_v1 bundle")


def test_netpolicy_accepts_s2_only_with_the_flag():
    from bloonsim.decision.behaviour import NetPolicy
    from bloonsim.decision.features import F, F2, G
    from bloonsim.decision.options import MAX_OPTIONS

    s2, s1 = _fn(_s2_arrays()), _fn(_s1_arrays())
    pol = NetPolicy(s2, s2=True)
    assert pol.features == "s2" and NetPolicy(s1).features == "s1"
    x = np.linspace(-1.0, 1.0, F2, dtype=np.float32)
    ox = np.ones((MAX_OPTIONS, G), np.float32)
    mask = np.zeros(MAX_OPTIONS, bool)
    mask[:3] = True
    logits, value = pol.score(x, ox, mask)
    assert logits.dtype == np.float32 and np.all(np.isfinite(logits[:3])) and np.all(np.isneginf(logits[3:]))
    assert value.shape == (2,) and pol.win_prob(x[None, :]).shape == (1,)
    with pytest.raises(ValueError, match="features 's2/o1'.*optype.features off"):
        NetPolicy(s2)                      # an s2 bundle on an s1 player
    with pytest.raises(ValueError, match="features 's1/o1'.*optype.features on"):
        NetPolicy(s1, s2=True)             # an s1 bundle on an s2 player
    with pytest.raises(ValueError, match=f"F={F}.*F={F2}"):
        NetPolicy(_fn(_bundle_arrays(3, "s2/o1", F)), s2=True)  # labelled s2, sized s1


def test_behaviour_feature_flag_selects_and_refuses(tmp_path):
    from bloonsim.decision.behaviour import NetPolicy, load_behaviour

    ok = load_behaviour(_write(tmp_path, "s2_on", features=True, arrays=_s2_arrays()))
    pol = ok.hooks.margin_policy()
    assert isinstance(pol, NetPolicy) and pol.features == "s2" and ok.hooks.optype_on("features")
    off = load_behaviour(_write(tmp_path, "s2_off", features=False, arrays=_s2_arrays()))
    with pytest.raises(ValueError, match="optype.features off"):
        off.hooks.margin_policy()
    s1_on = load_behaviour(_write(tmp_path, "s1_on", features=True, arrays=_s1_arrays()))
    with pytest.raises(ValueError, match="optype.features on"):
        s1_on.hooks.margin_policy()
    s1_off = load_behaviour(_write(tmp_path, "s1_off", features=False, arrays=_s1_arrays()))
    assert s1_off.hooks.margin_policy().features == "s1"


@pytest.mark.needs_game_data
def test_s2_bundle_scores_through_the_arbiter_and_the_shard_says_s2(gd, tmp_path):
    """The self-play learner (``selfplay.player``: the margin arbiter in ``act``, greedy) with the planted optype
    behaviour + ``optype.features`` + an ``s2`` bundle, park vs ``meta`` to round 6: every boundary row is F2 wide,
    its tail is the posterior (p sums to 1), the boundary records name the net policy and its hash, and the shard's
    meta says ``s2`` / F2 (``load_dataset(features="s2")`` reads it as is, no upgrade)."""
    from bloonsim.decision.arena import loadout_towers, make_player
    from bloonsim.decision.features import F, F2
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.pool import PlayerSpec
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.train import selfplay
    from bloonsim.train.data import load_dataset
    from bloonsim.train.traj import read_shard

    path = _write(tmp_path, "s2_play", features=True, arrays=_s2_arrays())
    shard = tmp_path / "shards" / "g00000_s0.npz"
    params = {"behaviour": str(path), "shard": str(shard), "sample_seed": 1, "temperature": 0.0, "epsilon": 0.0,
              "game": 0, "side": 0, "map": "park", "mseed": 11, "opponent": "meta"}
    rec = selfplay.player(PlayerSpec(factory=selfplay.FACTORY, params=tuple(sorted(params.items()))), gd)
    assert rec.writer.meta["features"] == "s2" and rec.writer.meta["F"] == F2
    sp = rec.inner
    pol = sp.arbiter.get_policy(sp)
    assert pol.name == "net" and pol.features == "s2"
    opp = make_player("meta", gd)
    cfg = MatchConfig(map_name="park", seed=11, core="cpp_full",
                      loadouts=(Loadout(loadout_towers(sp)), Loadout(loadout_towers(opp))))
    m = Match.new(cfg, gd)
    sp.bind_match(m, 0)
    slots = (PlayerSlot(player=sp, decision_period_ticks=6), PlayerSlot(player=opp, decision_period_ticks=6))
    start_players(m, slots)
    while m.result is None and m.state.round.current < 6:
        drive(m, slots, 600)
    assert sp.optype is not None
    margins = [r["margin"] for r in sp.spend_records if r.get("margin")]
    assert margins and all(mg["policy"] == {"name": "net", "model_hash": pol.model_hash} for mg in margins)
    xs = rec.writer.rows["x"]
    assert xs and all(x.shape == (F2,) and x.dtype == np.float32 for x in xs)
    for x in xs:
        assert abs(float(x[F:F + 6].sum()) - 1.0) < 1e-4 and np.all(x[F:F + 6] >= 0.0)
    out = rec.writer.close(0.0, end_tick=int(m.tick), end_round=int(m.state.round.current), lives_end=(150, 150))
    sh = read_shard(out)
    assert sh.meta["features"] == "s2" and sh.meta["F"] == F2 and sh.x.shape == (len(xs), F2)
    ds = load_dataset([out.parent], features="s2")
    assert ds.games == 1 and ds.upgraded == 0 and np.array_equal(ds.x, sh.x)
    with pytest.raises(ValueError, match="holds s2 features"):
        load_dataset([out.parent])  # an s1 model never reads an s2 shard


# ------------------------------------------------------------------------------------------------------------------
# the paired-run pitfall: --bot search@<c> --ablate behaviour=<x>
# ------------------------------------------------------------------------------------------------------------------

def test_ablate_behaviour_on_an_at_spec_is_refused():
    from bloonsim.eval.harness import parse_spec, variant_spec

    with pytest.raises(ValueError, match="search:default,behaviour=test_alt"):
        variant_spec("search@test_alt", "behaviour=s3_base")
    with pytest.raises(ValueError, match="both arms"):
        variant_spec("search:anytime@test_alt", "kill_finder=0,behaviour=s3_base")
    # the forms that pair: the base behaviour inside the preset, or plain search for champion 0
    v = variant_spec("search:default,behaviour=test_alt", "behaviour=s3_base")
    assert parse_spec(v)[0][1]["preset"].endswith("behaviour=s3_base")
    assert variant_spec("search", "behaviour=s3_base") == "search:default,behaviour=s3_base"
    # an @ spec with any other ablation is unchanged
    assert variant_spec("search:off@test_alt", "name=off") == "search:off,name=off@test_alt"
