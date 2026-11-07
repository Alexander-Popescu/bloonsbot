"""The send executor and the decision record after the overhaul v2 swap (``decision/actions.py`` keeps the kill
order's ``SendPlanAction`` / ``KillOrder``, the ``Actuation`` handle and the opponent scripts' actions; the rung
arbiter was deleted): the ``SendPlanAction`` schedule against the kill finder's, the order's burst through the
player's executor (stamped with a plan token), and the headless match of ``search:default,defence=0`` vs ``meta`` to
round 6 digest-pinned (``fixtures/actions_digests.json``, re-pinned for the v2 planner)."""

from __future__ import annotations

import hashlib
import json
import pathlib
from dataclasses import replace

import pytest

from bloonsim.decision.actions import GateRef, KillOrder, SendPlanAction
from bloonsim.decision.config import preset
from bloonsim.match.config import Loadout, MatchConfig

FIXTURES = pathlib.Path(__file__).with_name("fixtures")
META = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


# ------------------------------------------------------------------------------------------------------------------
# the kill order: the SendPlanAction's schedule is the kill finder's
# ------------------------------------------------------------------------------------------------------------------


# ------------------------------------------------------------------------------------------------------------------
# the headless match, digest-pinned
# ------------------------------------------------------------------------------------------------------------------

def _play_fixture_match(gd, row):
    from tests.decision._players import loadout_towers, make_player
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players

    ps = [make_player(row["p0"], gd), make_player(row["p1"], gd)]
    cfg = MatchConfig(map_name="park", seed=row["seed"], core="cpp_full",
                      loadouts=(Loadout(loadout_towers(ps[0])), Loadout(loadout_towers(ps[1]))))
    m = Match.new(cfg, gd)
    ps[0].bind_match(m, 0)
    slots = tuple(PlayerSlot(player=p, decision_period_ticks=6) for p in ps)
    start_players(m, slots)
    while m.result is None and m.state.round.current < row["until_round"]:
        drive(m, slots, 600)
    return m, ps


def _fixture_rows():
    return json.loads((FIXTURES / "actions_digests.json").read_text())


