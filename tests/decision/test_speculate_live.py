"""The speculation layer under the LIVE construction (e10_match10b: no 'speculate' orders line in 592 decisions).

Cause: ``Behaviour.params`` holds flattened dotted keys ("speculate.on"), so ``Speculator.from_behaviour``'s
``behaviour.get("speculate")`` was None and the player's ``spec`` stayed None live although pro.json has the block on.
"""

from __future__ import annotations

import pytest

from bloonsim.match.config import Loadout, MatchConfig


@pytest.mark.needs_game_data
def test_live_player_has_spec_and_writes_the_line(gd) -> None:
    from bloonsim.live.loop import make_search_player
    from bloonsim.live.memobs import memory_visibility
    from bloonsim.match.match import Match, match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    cfg = MatchConfig(map_name="concrete_alley", seed=1,
                      loadouts=(Loadout(("BananaFarm", "Bloonchipper", "MonkeyAce")),
                                Loadout(("DartMonkey", "NinjaMonkey", "MonkeyApprentice"))))
    sc = Scenario(config=cfg, round=6, time_into_round=1.0,
                  players=(PlayerSpec(cash=3000.0, income=250.0, lives=150),
                           PlayerSpec(cash=650.0, income=250.0, lives=150)))
    m = Match.from_state(build_state(sc, gd), gd)
    # the live run's path (e10_match10b header: player search:default@pro): deferred thinks on a ThreadRunner
    lp = make_search_player(gd, 0, match_info(m.state, gd, 0), preset_name="default,behaviour=pro", workers=0,
                            think_mode="deferred", echo=None)
    p = lp.player
    assert p.behaviour.name == "pro"
    assert p._deferred and type(p.think_runner).__name__ == "ThreadRunner"
    assert p.spec is not None, "speculate.on in pro.json but the live player has no Speculator"
    launched: list = []
    p._launch = lambda obs, tk, inp, run, finish: launched.append(tk)  # no fork runs in the test
    obs = build_observation(m.state, gd, 0, memory_visibility(), max(0, int(m.state.tick) - 1))
    p.orders = []
    p._spec_step(obs)
    lines = [o for o in p.orders if " speculate " in o]
    assert lines and lines[-1].startswith(f"t{obs.tick} r{obs.round} speculate queued "), p.orders
    assert not any("items error" in o for o in p.orders), p.orders
    assert p.spec.kinds == frozenset({"kill"})  # pro.json speculate.kinds: only the kinds a consumer reads
    kw = p._spec_read_kw(obs)  # the kill think's read-first keywords (queries._KILL_KW -> find_kill)
    assert kw["cache"] is p.spec and kw["now"] == int(obs.tick) and kw["sig"] == p._spec_sig(obs)


def test_config_parked_by_a_concurrent_clone_is_waited_for() -> None:
    """e10_match11: 5 'speculate items error AttributeError: NoneType ... max_round' (fast/bridge.py state_pack):
    ``snapshot.clone_state`` parks ``config`` (None) on the state it pickles, and another thread packed the shared
    belief in that gap. ``_config_of`` waits for the clone to put it back."""
    import threading
    import time
    from types import SimpleNamespace

    from bloonsim.fast.bridge import _config_of

    cfg = SimpleNamespace(max_round=40)
    ms = SimpleNamespace(config=None)

    def restore() -> None:
        time.sleep(0.02)
        ms.config = cfg

    th = threading.Thread(target=restore)
    th.start()
    try:
        assert _config_of(ms) is cfg
    finally:
        th.join()
    assert _config_of(SimpleNamespace(config=cfg)) is cfg


def test_config_less_state_pack_through_clone_race() -> None:
    """The real race: one thread clones a state (config parked) while this one packs it; never AttributeError."""
    import threading

    from bloonsim.match import snapshot
    from bloonsim.fast import bridge

    ms = type("MS", (), {})()
    ms.config = object()
    seen: list = []

    def park() -> None:  # what clone_state does to the original during its pickle
        old = ms.config
        for _ in range(200):
            ms.config = snapshot._CONFIG_PLACEHOLDER
            ms.config = old

    th = threading.Thread(target=park)
    th.start()
    try:
        for _ in range(200):
            seen.append(bridge._config_of(ms))
    finally:
        th.join()
    assert all(c is not None for c in seen)


