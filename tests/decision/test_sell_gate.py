"""[dec-farm] The sell gate and the banana collection (E10 match 4, ``game_data/live_sessions/e10_match4``).

The owner watched match 4: "wtf is that banana farm usage. you place it, barely collect it and sell it?" and ruled
"you shouldnt sell if a rush might come bruh sell if it DOES come". The match's two farms (line steps 0 at t774
and 6 at t15960, $1,100 each) each paid 4 bananas of $60 (every banana collected, none expired: the collection
was not the fault) and were each sold for $880 by the reaction policy's ``sell_buy``:

* t2911 (round 3, cash $739, lives 119, no opponent wave on our track): ``MonkeyGlue+sell_buy`` armed by the
  threat think at t2790 for a *possible* rush (6xBlueSpaced1), fired by the leak trigger (``trigger rbe=0
  leak=True``: the natural round's bloons); the sale bought three Ace upgrades ($900);
* t18686 (round 18, cash $3,973): a rush event (LeadSpaced1+BlackGroup1x2, RBE 112) fired
  ``abilities+MonkeyGlue+sell_buy``: the sale went out though the cash covered every purchase ($3,500).

The rule (``ReactionConfig.sell_rush_only``, behaviour key ``react.sell_rush_only``, default on): a SellTower goes
out only while a rush is on our field (the arming's trigger on the window of opponent waves first seen on our
track, never a leak alone) and only for the cash the reaction's purchases lack; the vulnerability finder's joint
set buys the upgrades from the cash (``upgrades``) and arms the selling ``sell_buy`` only when that set breaks.
Positions planted from the match's decision rows (towers, cash, lives); the dry chain on the match's trace.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bloonsim.match.config import Loadout, MatchConfig

MATCH4 = (Path(__file__).resolve().parents[2] / "game_data" / "live_sessions" / "e10_match4" / "traces" / "validation"
          / "btdb_20261104_163025_supermonkey_Arena_m1.btrace")
if not MATCH4.is_file():  # a worktree: the session data lives in the main checkout only
    MATCH4 = Path(__file__).resolve().parents[4] / MATCH4.relative_to(Path(__file__).resolve().parents[2])

US = ("BananaFarm", "Bloonchipper", "MonkeyAce")
THEM = ("BombTower", "SpikeFactory", "SniperMonkey")
#: match 4's board at t2911 (decision row: MonkeyAce 0-0 at 117.8,238.0, BananaFarm at 195.6,297.6)
ACE = (117.8, 238.0)
FARM = (195.6, 297.6)


def _state(gd, cash, *, round_=3, lives=119, towers=None):
    from bloonsim.match.scenario import PlayerSpec, Scenario, TowerSpec, build_state

    if towers is None:
        towers = (TowerSpec("MonkeyAce", *ACE), TowerSpec("BananaFarm", *FARM))
    cfg = MatchConfig(map_name="supermonkey", loadouts=(Loadout(US), Loadout(THEM)), seed=1)
    sc = Scenario(config=cfg, round=round_, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=259.0, lives=lives, towers=tuple(towers)),
                           PlayerSpec(cash=1150.0, income=250.0, lives=150)),
                  natural_waves="none", trust_positions=True)
    return build_state(sc, gd)


def _farm_id(ms):
    return next(t.id for t in ms.sides[0].towers.values() if t.type_name == "BananaFarm")


def _policy(gd, ms, cash, *, candidates=(), kind="sell_buy"):
    from bloonsim.decision.reactions import ReactionConfig, ReactionPolicy, Trigger, reaction_catalogue

    cfg = ReactionConfig(delay_ticks=0, sell_rush_only=True)
    cat = reaction_catalogue(ms, gd, 0, cfg, candidates=candidates)
    r = next(x for x in cat if x.kind == kind)
    pol = ReactionPolicy(gd, 0, cfg)
    t0 = int(ms.tick)
    pol.arm((r,), t0, Trigger("rbe", 60.0))
    from bloonsim.decision.reactions import ReactionView

    assert pol.decide(ReactionView(tick=t0, lives=130, cash=cash)) == []  # nothing on the field yet
    return pol, r, t0


def _sells(acts):
    return [a for a in acts if type(a).__name__ == "SellTower"]


@pytest.mark.needs_game_data
def test_match4_t2911_leak_trigger_never_sells_the_farm(gd):
    """t2911: the possible-rush arming fires on a life lost to the round: the upgrades the cash covers, no sale."""
    from bloonsim.decision.reactions import ReactionView

    ms = _state(gd, 739.0)
    pol, r, t0 = _policy(gd, ms, 739.0)
    assert _sells(r.actions) and r.sell_values[0][0] == _farm_id(ms)  # the armed set would sell the farm
    acts = pol.decide(ReactionView(tick=t0 + 6, lives=119, cash=739.0))  # leak, no opponent wave
    assert acts and not _sells(acts)
    assert all(type(a).__name__ == "UpgradeTower" for a in acts)
    assert any("no rush on the field: no sale" in e.what for e in pol.log)


@pytest.mark.needs_game_data
def test_rush_on_the_field_and_cash_short_sells_to_fund_the_fix(gd):
    """The same position with an opponent wave on our track (RBE over the gate) and $739: the farm goes first."""
    from bloonsim.decision.reactions import ReactionView

    ms = _state(gd, 739.0)
    pol, r, t0 = _policy(gd, ms, 739.0)
    acts = pol.decide(ReactionView(tick=t0 + 6, lives=130, started=[120], names=["BlueSpaced1"], cash=739.0))
    assert _sells(acts) == [a for a in r.actions if type(a).__name__ == "SellTower"]
    assert type(acts[0]).__name__ == "SellTower" and int(acts[0].tower_id) == _farm_id(ms)


@pytest.mark.needs_game_data
def test_match4_t18686_rush_with_the_cash_there_keeps_the_farm(gd):
    """t18686: the rush is on the field but the cash ($3,973) covers the purchases: no sale."""
    from bloonsim.decision.reactions import ReactionView

    ms = _state(gd, 739.0)
    pol, r, t0 = _policy(gd, ms, 739.0)
    rich = r.buy_cost + 100.0
    acts = pol.decide(ReactionView(tick=t0 + 6, lives=130, started=[112], names=["BlackGroup1"], cash=rich))
    assert acts and not _sells(acts)
    assert any("no sale" in e.what for e in pol.log)


@pytest.mark.needs_game_data
def test_possible_rush_buy_with_eco_sell_waits_without_a_rush(gd):
    """A ``buy:`` reaction funded by the farm's sale: no rush on the field = no sale (it waits for its cash);
    with the rush on the field and the cash short, the farm is sold for it."""
    from types import SimpleNamespace

    from bloonsim.decision.reactions import ReactionView
    from bloonsim.match.actions import PlaceTower

    ms = _state(gd, 300.0)
    cand = SimpleNamespace(actions=(PlaceTower("Bloonchipper", 102.74, 210.37),), cost=600.0, label="new:Bloonchi")
    pol, r, t0 = _policy(gd, ms, 300.0, candidates=(cand,), kind="buy")
    assert _sells(r.actions)
    assert pol.decide(ReactionView(tick=t0 + 6, lives=119, cash=300.0)) == []  # leak: waits, no sale
    acts = pol.decide(ReactionView(tick=t0 + 12, lives=119, started=[120], names=["BlueSpaced1"], cash=300.0))
    assert type(acts[0]).__name__ == "SellTower" and any(type(a).__name__ == "PlaceTower" for a in acts)


@pytest.mark.needs_game_data
def test_gate_off_keeps_the_rule_before(gd):
    from dataclasses import replace

    from bloonsim.decision.reactions import ReactionView

    ms = _state(gd, 739.0)
    pol, r, t0 = _policy(gd, ms, 739.0)
    pol.cfg = replace(pol.cfg, sell_rush_only=False)
    acts = pol.decide(ReactionView(tick=t0 + 6, lives=119, cash=739.0))
    assert _sells(acts)


@pytest.mark.needs_game_data
def test_finder_arms_the_sale_only_when_the_cash_upgrades_fail(gd):
    """t18686's armed set was the joint ``abilities+MonkeyGlue+sell_buy``: under the gate the joint set buys the
    upgrades from the cash (``upgrades``); the selling joint is the first rescue set, no cheaper set sells."""
    from bloonsim.decision.reactions import ReactionConfig, reaction_catalogue
    from bloonsim.decision.vulnfinder import reaction_sets

    ms = _state(gd, 739.0)
    cat = reaction_catalogue(ms, gd, 0, ReactionConfig(sell_rush_only=True))
    ups = next(r for r in cat if r.kind == "upgrades")
    assert not _sells(ups.actions) and ups.actions
    sets, joint, rescue = reaction_sets(cat)
    assert "upgrades" in {r.kind for r in joint} and "sell_buy" not in {r.kind for r in joint}
    assert not any(r.kind == "sell_buy" for s in sets for r in s)
    assert {r.kind for r in rescue[0]} == ({r.kind for r in joint} - {"upgrades"}) | {"sell_buy"}
    old = reaction_catalogue(ms, gd, 0, ReactionConfig())  # the gate off: the catalogue and sets before
    assert not any(r.kind == "upgrades" for r in old)
    assert "sell_buy" in {r.kind for r in reaction_sets(old)[1]}


def _player(gd, ms, behaviour="pro"):
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer
    from bloonsim.match.match import match_info

    p = SearchPlayer(preset(f"default,behaviour={behaviour}"), gd=gd)
    p.reset(match_info(ms, gd, 0))
    p.model = None
    return p


@pytest.mark.needs_game_data
def test_live_player_arms_the_gate_and_drops_sell_funded_kills(gd):
    ms = _state(gd, 739.0)
    p = _player(gd, ms)
    assert p._sell_rush_only()
    assert p.reactions is not None and p.reactions.cfg.sell_rush_only


@pytest.mark.needs_game_data
def test_planted_farm_cycle_every_banana_is_collected(gd):
    """A farm planted on match 4's spot for 40 s (five pickups): the live player's collect policy, called at the
    live decision cadence (6 ticks), collects every pickup the farm drops, about 0.5 s after it settles; none
    expires (match 4 live: 8 of 8 collected, 3 by the cursor resting on the farm, 5 by CollectAt hovers)."""
    from bloonsim.match.match import Match
    from bloonsim.match.scenario import TowerSpec

    ms = _state(gd, 0.0, towers=(TowerSpec("BananaFarm", *FARM),), round_=4)
    m = Match.from_state(ms, gd)
    p = _player(gd, ms)
    seen: dict[int, float] = {}
    gone: dict[int, str] = {}
    cash0 = float(m.state.players[0].cash)
    while m.state.tick < 2400:  # rounds 4-5 of a planted match: five pickups (the sim's farm table)
        obs = m.observe(0)
        now = {c.id: c for c in (obs.my_board.collectables or ())}
        for cid, exp in seen.items():
            if cid not in now and cid not in gone:
                gone[cid] = "expired" if exp <= 0.2 else "collected"
        for cid, c in now.items():
            seen[cid] = float(c.expires_in)
        out: list = []
        p._bananas(obs, out)
        if out:
            m.submit(0, [q.action for q in out], at_tick=m.state.tick)
        m.step(6)
    assert len(seen) >= 5, f"the farm dropped {len(seen)} pickups"
    assert not [c for c, w in gone.items() if w == "expired"]
    assert sorted(gone) == sorted(seen) and set(gone.values()) == {"collected"}
    assert float(m.state.players[0].cash) >= cash0 + 60.0 * len(seen)


@pytest.mark.needs_game_data
def test_bananas_before_eco_in_the_decision(gd):
    """A pickup out and an eco send open: the decision's CollectAt goes before its first send."""
    from bloonsim.engine import collectables as col
    from bloonsim.engine.phases import StepContext
    from bloonsim.engine.tasks import add_live_task
    from bloonsim.f32 import f32
    from bloonsim.match.observation import build_observation

    ms = _state(gd, 1000.0, round_=5)
    side = ms.sides[0]
    ctx = StepContext(ms=ms, gd=gd, tick=int(ms.tick))
    c = col.CollectableState(id=997, owner_tower=_farm_id(ms), owner_player=0, x=f32(210.0), y=f32(290.0),
                             value=60.0, duration=f32(15.0))
    c.elapsed = f32(14.5)  # near expiry: the policy hovers it whether it settled or not
    add_live_task(side, ctx, c)
    p = _player(gd, ms)
    obs = build_observation(ms, gd, 0, ms.config.visibility[0], ms.tick)
    assert obs.my_board.collectables
    out = p._spend(obs, (), ())
    kinds = [q.kind for q in out]
    assert "collect" in kinds
    if "send" in kinds:  # [farm.first, 2026-11-05] the farm rung may spend the eco cash: no send then
        assert kinds.index("collect") < kinds.index("send")
    assert kinds[0] == "collect"  # before the line step too: only a rush reaction goes first


@pytest.mark.needs_game_data
def test_match4_dry_chain_collects_and_keeps_the_farm(tmp_path):
    """The dry chain on match 4's trace to t3000 (the live preset): the bananas' hovers planned, no SellTower (on
    main the replay sold farm 66 at t2935, a plan error once the trace's own sale at t2931 removed it: exit 1)."""
    if not MATCH4.is_file():
        pytest.skip(f"{MATCH4} not present (live session data is git-ignored)")
    from bloonsim.live import run as R

    act = tmp_path / "act.jsonl"
    dec = tmp_path / "dec.jsonl"
    code = R.main(["replay", str(MATCH4), "--calib", "synthetic", "--fast", "--workers", "0", "--think-mode",
                   "inline", "--preset", "default,behaviour=pro", "--actuation-log", str(act), "--decision-log",
                   str(dec), "--max-ticks", "3000"], out=lambda s: None)
    assert code == 0
    rows = [json.loads(x) for x in act.read_text().splitlines() if x.strip()]
    kinds = [r["kind"] for r in rows]
    assert kinds.count("CollectAt") >= 2 and "SellTower" not in kinds
    text = dec.read_text()
    # [react-natural-leak] the r3 leaks are the natural round's (no send of his): the reaction buys nothing (its
    # sell_buy was cut by the sell gate before), the survival scan decides
    assert "natural leak 2 lives, no send of his: targeting only" in text
    assert "sell gate sell_buy" not in text
