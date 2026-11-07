"""``Observation.own_field_sends`` (B4a): the opponent's waves a player sees on its own track, listed exactly once as
``new`` in the first observation after their first bloon spawned, with that spawn tick; the native builder
(fs_obs.cpp) agrees with the Python one.

Ground truth: the Python engine run one tick at a time with ``engine.spawning.tick_wave`` wrapped, recording the tick
of each sent wave's first spawn. Sends: a pre-filled queue (scenario: the head has no SEND_STARTED event, promotions
emit one) with single-bloon sets that spawn and leave the queue between two observations, then sends bought during
the match (arrival in an empty queue).
"""

from __future__ import annotations

import pytest

from bloonsim.match.config import Loadout, MatchConfig

pytestmark = pytest.mark.needs_game_data

META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
PERIOD = 6
QUEUE = ("PinkGroup1", "CeramicGroup1", "MOABGroup1", "RainbowSpaced1", "CeramicSpaced1")


def _state(gd):
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="park", loadouts=(Loadout(META), Loadout(META)), seed=1, core="cpp_full")
    sc = Scenario(config=cfg, round=30, time_into_round=0.0,
                  players=(PlayerSpec(cash=0.0, income=300.0, lives=100000),
                           PlayerSpec(cash=1e6, income=300.0, lives=100000)),
                  incoming_sends=(QUEUE, ()), natural_waves="none")
    return build_state(sc, gd)


def _later_sends(gd):
    """A spaced multi-bloon set and two single-bloon sets bought by player 1 during the match."""
    from bloonsim.match.sends import is_moab_class

    spaced = next(d.name for d in gd.sends if d.quantity >= 5 and not is_moab_class(gd, d.bloon)
                  and "Spaced" in d.name)
    return (spaced, "CeramicGroup1", "PinkGroup1")


def test_lookback_covers_every_first_spawn_delay(gd):
    from bloonsim.match.observation import OWN_SEND_LOOKBACK_TICKS, sent_first_delay, sent_step

    worst = max(sent_first_delay(sent_step(int(d.quantity), float(d.interval))) for d in gd.sends)
    assert worst + 1 <= OWN_SEND_LOOKBACK_TICKS, worst


def test_each_wave_listed_once_at_its_first_spawn(gd, monkeypatch):
    from bloonsim.engine import spawning
    from bloonsim.fast import Rollout
    from bloonsim.match.actions import SendBloons

    truth: list[tuple[int, str]] = []
    orig = spawning.tick_wave

    def tick_wave(side, gd_, ctx, w):
        before = w.remaining_count
        out = orig(side, gd_, ctx, w)
        if w.sent and side.index == 0 and before == int(gd_.send(w.bloonset).quantity) and w.remaining_count < before:
            truth.append((int(ctx.tick), w.bloonset))
        return out

    monkeypatch.setattr(spawning, "tick_wave", tick_wave)
    st = _state(gd)
    py = Rollout(st, gd, native=False)  # ground truth and the Python builder
    nat = Rollout(st, gd, require_native=False)  # observed natively only (never exported)
    nat_twin = nat.clone()  # exported, Python builder
    assert nat.is_native
    vis = st.config.visibility[0]
    later = _later_sends(gd)
    seen: list[tuple[int, str]] = []
    heads = 0
    since = py.tick
    end = py.tick + 3600
    buy_at = py.tick + 1500
    while py.tick < end:
        if py.tick == buy_at:
            for k, name in enumerate(later):
                for r in (py, nat, nat_twin):
                    r.submit(1, SendBloons(name), at_tick=buy_at + 1 + 40 * k)
        for _ in range(PERIOD):
            py.step(1)
        nat.step(PERIOD)
        nat_twin.step(PERIOD)
        o = py.observe(0, vis, since, native=False)
        a = nat.observe(0, vis, since)
        b = nat_twin.observe(0, vis, since, native=False)
        assert a == b and a.own_field_sends == o.own_field_sends, (py.tick, a.own_field_sends, o.own_field_sends)
        for f, bs, bloon, spawned, q, new in o.own_field_sends:
            assert bloon == gd.send(bs).bloon and 1 <= spawned <= q == gd.send(bs).quantity
            assert f < o.tick and (new == (f >= since))
            if new:
                seen.append((f, bs))
            else:
                heads += 1
        since = o.tick
    assert not nat.obs_fallbacks
    assert len(truth) == len(QUEUE) + len(later), truth
    assert seen == truth
    assert heads > 0  # a long wave is listed again (not new) while it spawns
