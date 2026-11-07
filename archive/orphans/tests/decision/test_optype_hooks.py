"""[archived from tests/decision/test_optype_hooks.py at bbeff39a, test_bounds_by_type_block_keeps_the_preset_hashes]
The champion-registry half of that test: champion 0's entry in ``decision/champions.json`` still matches this
checkout's bounds hashes (``decision.champions``, archived as archive/orphans/bloonsim/decision/champions.py). Revive:
put ``champions.py`` / ``champions.json`` back under bloonsim/decision/ and these lines back into that test."""

from __future__ import annotations


def test_champion_zero_matches_the_bounds_hashes():
    from bloonsim.decision import champions as ch

    # the presets' hashes are version 3's: champion 0's registry entry still matches this checkout's bounds
    zero = next(e for e in ch.champions() if int(e["id"]) == 0)
    assert ch.bounds_hashes() == zero["bounds"]
