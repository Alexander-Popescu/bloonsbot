"""The speculation layer under the LIVE construction (e10_match10b: no 'speculate' orders line in 592 decisions).

Cause: ``Behaviour.params`` holds flattened dotted keys ("speculate.on"), so ``Speculator.from_behaviour``'s
``behaviour.get("speculate")`` was None and the player's ``spec`` stayed None live although pro.json has the block on.
"""

from __future__ import annotations

import pytest

from bloonsim.match.config import Loadout, MatchConfig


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
