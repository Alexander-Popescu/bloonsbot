"""The Match: create, submit actions, step, observe, fork.  [WS5]

``Match`` wraps one ``MatchState`` and the process-wide ``GameData``. It is the only entry point that mutates
state. Players never get the state, only Observations.

``step()`` runs one tick (ES §1.1, §2.1):
1. ``phases.PRE_ORDER`` with ``ctx.slot = None``.
2. For each slot in ``constants.SLOT_ORDER``: ``phases.SLOT_PHASE_ORDER`` with ``ctx.slot = slot``. A slot whose
   game is over is skipped, like the engine's game-over gating.
3. ``phases.POST_ORDER``. Then ``tick += 1``.
``dt`` is always ``constants.DT`` (float32 1/60).

Actions: a player's own actions apply to their own field at APPLY_ACTIONS of the stamped tick. Their cross-field
effects (sends, Bloon Boost) travel through ``match.network``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.engine.phases import StepContext
    from bloonsim.match.actions import Action, ActionResult, StampedAction
    from bloonsim.match.config import MatchConfig
    from bloonsim.match.observation import Observation
    from bloonsim.match.state import MatchResult, MatchState


def validate_config(config: "MatchConfig", gd: "GameData") -> None:
    """Raise ValueError for an unknown map/side, an illegal loadout (count, unknown tower, power rules)."""
    raise NotImplementedError("WS5")


def new_state(config: "MatchConfig", gd: "GameData") -> "MatchState":
    """Initial state: Setup.Money, Setup.Health, GiveCashAmount, power trackers, empty sides, RNG from seed."""
    raise NotImplementedError("WS5")


class Match:
    def __init__(self, state: "MatchState", gd: "GameData") -> None:
        self.state = state
        self.gd = gd

    # ---- construction ----
    @classmethod
    def new(cls, config: "MatchConfig", gd: "GameData") -> "Match":
        raise NotImplementedError("WS5")

    @classmethod
    def from_state(cls, state: "MatchState", gd: "GameData") -> "Match":
        """Wrap an existing (e.g. cloned or scenario-built) state; checks the data fingerprint."""
        raise NotImplementedError("WS5")

    def fork(self) -> "Match":
        """Independent copy (snapshot.clone_state) sharing ``gd``."""
        raise NotImplementedError("WS5")

    # ---- time ----
    @property
    def tick(self) -> int:
        return self.state.tick

    @property
    def dt(self) -> float:
        from bloonsim.constants import DT

        return DT

    @property
    def time(self) -> float:
        return self.state.time

    @property
    def result(self) -> "MatchResult | None":
        return self.state.result

    # ---- actions ----
    def submit(self, player: int, actions: Sequence["Action"], at_tick: int | None = None) -> list["StampedAction"]:
        """Stamp actions for ``at_tick`` (default: the next tick to run) in submit order."""
        raise NotImplementedError("WS5")

    # ---- stepping ----
    def step(self, n: int = 1) -> None:
        """Run ``n`` ticks (stops early when the match ends)."""
        raise NotImplementedError("WS5")

    def run_until(self, *, tick: int | None = None, time: float | None = None, round_start: int | None = None,
                  max_ticks: int | None = None) -> None:
        raise NotImplementedError("WS5")

    # ---- observation ----
    def observe(self, player: int, since_tick: int | None = None) -> "Observation":
        """Visibility-filtered observation for ``player`` (config.visibility[player])."""
        raise NotImplementedError("WS5")


# ---- phase functions bound by engine.phases.PHASE_IMPL ----

def apply_pending_actions(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase APPLY_ACTIONS: pop the actions stamped <= tick, order them by (tick, player, seq), then validate,
    apply and record an ActionResult (plus ACTION_REJECTED events).

    Dispatch:
    * PlaceTower / UpgradeTower / SellTower / SetTargeting / SetAimPoint -> engine.towers / placement;
    * UseAbility / TowerCommand -> engine.abilities / subtowers;
    * SendBloons -> match.sends;
    * ActivatePower -> match.powers;
    * CollectAt / WithdrawBank -> engine.collectables."""
    raise NotImplementedError("WS5")


def check_match_end(ms: "MatchState", gd: "GameData", ctx: "StepContext") -> None:
    """Phase END_CHECK: a player with ``game_over`` loses (both -> "both_dead"); config limits -> "limit"."""
    raise NotImplementedError("WS5")


def apply_action(ms: "MatchState", gd: "GameData", ctx: "StepContext", sa: "StampedAction") -> "ActionResult":
    raise NotImplementedError("WS5")
