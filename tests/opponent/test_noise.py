"""Belief noise hooks (``decision/noise.py``).

* empty specs are byte-equal: no params, no record key; the digest fixtures are the gate's own tests
  (``test_actions``, ``test_declog``, conformance goldens, ``tests/live``);
* every perturbation is planted and checked: ``build_belief`` with ``belief_noise`` changes only the opponent's
  cash / income of the clone, by the keyed draw.

The observation-noise wrapper (``eval/noise.py``) and its harness tests are archived with the evaluation harness
(``archive/eval_harness/tests/decision/test_noise.py``, 2026-11-07).
"""

from __future__ import annotations

import pytest

from bloonsim.opponent.belief_noise import BeliefNoiseSpec, canonical, draws, entropy, parse_belief_noise, perturb_belief


# ---------------------------------------------------------------------------------------------------------------- specs

def test_belief_spec_parse_and_config_field() -> None:
    from bloonsim.behaviour.config import SearchConfig, preset
    from bloonsim.live.declog import BEHAVIOUR_FIELDS, compute_hash

    assert parse_belief_noise("cash:0.10,income:0.05") == BeliefNoiseSpec(cash=0.1, income=0.05)
    for text in ("cash:0.1+income:0.05", "cash:0.1;income:0.05", "income:0.05 cash:0.1", "cash:0.1/income:0.05"):
        assert parse_belief_noise(text) == BeliefNoiseSpec(cash=0.1, income=0.05)
    assert canonical("income:0.05,cash:0.10") == "cash:0.1+income:0.05"
    assert canonical("") == "" and canonical("cash:0") == "" and not BeliefNoiseSpec().active
    for bad in ("lives:0.1", "cash", "cash:1.0", "cash:-0.1", "cash:0.1,cash:0.2"):
        with pytest.raises(ValueError):
            parse_belief_noise(bad)
    # a compute field, off by default, settable inside a preset string ("+" separators)
    assert SearchConfig().belief_noise == "" and preset("default").belief_noise == ""
    assert "belief_noise" not in BEHAVIOUR_FIELDS
    noisy = preset("default,belief_noise=cash:0.1+income:0.05")
    assert noisy.belief_noise == "cash:0.1+income:0.05"
    assert compute_hash(noisy) != compute_hash(preset("default"))


def test_entropy_has_no_process_hash() -> None:
    assert entropy((5, 12, 0, "kill")) == [0x6265, 5, 12, 0, 4, 107, 105, 108, 108]
    assert entropy((-1,))[1] == (1 << 64) - 1
    sp = BeliefNoiseSpec(cash=0.2, income=0.1)
    a = draws(sp, (5, 12, 0, "vuln"))
    assert a == draws(sp, (5, 12, 0, "vuln")) and a != draws(sp, (5, 12, 0, "kill")) != draws(sp, (5, 13, 0, "kill"))
    assert abs(a[0]) <= 0.2 and abs(a[1]) <= 0.1
    # a component's draw does not depend on the other component being on
    assert draws(BeliefNoiseSpec(cash=0.2), (5, 12, 0, "vuln"))[0] == a[0]


# ------------------------------------------------------------------------------------------------------------ belief

@pytest.fixture(scope="module")
def gd():
    from bloonsim.data.gamedata import load_game_data

    return load_game_data()


class _Believer:
    """Plays ``inner`` and keeps an OpponentBelief fed with its Observations (test-only access to the match)."""

    name = "believer"

    def __init__(self, inner, gd) -> None:
        self.inner, self.gd, self.belief = inner, gd, None

    def reset(self, info) -> None:
        from bloonsim.opponent.interval_belief import OpponentBelief

        self.inner.reset(info)
        self.belief = OpponentBelief(self.gd, info.player, map_name=info.map_name, map_side=info.my_map_side)

    def act(self, obs):
        self.belief.update(obs)
        return self.inner.act(obs)


@pytest.fixture(scope="module")
def believed(gd):
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from tests.decision._players import loadout_towers, make_player

    me = _Believer(make_player("meta", gd), gd)
    opp = make_player("meta", gd)
    cfg = MatchConfig(map_name="park", seed=7,
                      loadouts=(Loadout(loadout_towers(me.inner)), Loadout(loadout_towers(opp))))
    m = Match.new(cfg, gd)
    slots = (PlayerSlot(player=me, decision_period_ticks=6), PlayerSlot(player=opp, decision_period_ticks=6))
    start_players(m, slots)
    while m.result is None and m.state.round.current < 4:
        drive(m, slots, 120)
    return m, me.belief


@pytest.mark.needs_game_data
@pytest.mark.parametrize("consumer", ["vuln", "kill"])
def test_build_belief_noise_changes_only_the_opponent_economy(gd, believed, consumer) -> None:
    from bloonsim.opponent.interval_belief import build_belief
    from bloonsim.behaviour.config import preset
    from bloonsim.match.snapshot import state_digest

    m, belief = believed
    ms = m.state
    before = state_digest(ms)
    base = build_belief(ms, gd, 0, belief, preset("default"), consumer=consumer)
    empty = build_belief(ms, gd, 0, belief, preset("default,belief_noise="), consumer=consumer)
    assert state_digest(empty) == state_digest(base)  # an empty spec is the clone of main
    spec = "cash:0.2+income:0.1"
    noisy = build_belief(ms, gd, 0, belief, preset(f"default,belief_noise={spec}"), consumer=consumer)
    u_cash, u_inc = draws(parse_belief_noise(spec), (int(ms.config.seed), int(ms.tick), 0, consumer))
    assert u_cash != 0.0 and u_inc != 0.0 and abs(u_cash) <= 0.2 and abs(u_inc) <= 0.1
    o_b, o_n = base.players[1], noisy.players[1]
    assert o_b.cash > 0 and o_b.income > 0
    assert o_n.cash == float(o_b.cash) * (1.0 + u_cash) and o_n.income == float(o_b.income) * (1.0 + u_inc)
    assert noisy.players[0].cash == base.players[0].cash and noisy.players[0].income == base.players[0].income
    # nothing else of the clone moved
    o_n.cash, o_n.income = o_b.cash, o_b.income
    assert state_digest(noisy) == state_digest(base)
    # deterministic: the same key gives the same clone; another tick key another draw
    again = build_belief(ms, gd, 0, belief, preset(f"default,belief_noise={spec}"), consumer=consumer)
    assert again.players[1].cash == float(o_b.cash) * (1.0 + u_cash)
    assert draws(parse_belief_noise(spec), (int(ms.config.seed), int(ms.tick) + 1, 0, consumer))[0] != u_cash
    # the true match state is untouched
    assert state_digest(ms) == before


def test_perturb_belief_off_touches_nothing() -> None:
    from types import SimpleNamespace

    b = SimpleNamespace(players=[SimpleNamespace(cash=1.0, income=2.0), SimpleNamespace(cash=3.0, income=4.0)])
    assert perturb_belief(b, 0, "", (1, 2)) is None and perturb_belief(b, 0, BeliefNoiseSpec(), (1, 2)) is None
    assert (b.players[1].cash, b.players[1].income) == (3.0, 4.0)
    u = perturb_belief(b, 0, "income:0.5", (1, 2))
    assert b.players[1].cash == 3.0 and b.players[1].income == 4.0 * (1.0 + u[1]) and b.players[0].income == 2.0
