"""The game state: the one contract from perception (memory or the simulator) to the decision side.  [contract]

Three layers, two contracts (owner, 2026-11-03: "state in, like your towers, opponents towers, money of both, etc.
then decision can scan rush vulnerabilities on both sides and do the future analysis it was doing"; "keep everything
separate. well define the interfaces between the bot decision logic and the enactment logic on the game"):

    perception (memory importer | simulator)  --GameState-->  decision  --Action-->  enactment (bloonsim.live.enact)

**The contract.** Per decision the decision side gets exactly one :class:`GameState` and nothing else:

* ``obs``: the engine's ``bloonsim.match.observation.Observation`` (frozen dataclasses, no reference into any live
  object), built by the one builder ``build_observation(ms, gd, player, VisibilityConfig.memory(), since_tick)``
  over a ``MatchState``: the importer's (memory, :func:`state_from_importer`) or the simulator's
  (:func:`state_from_sim`). The decision code reads only this (``docs/decision/DESIGN.md`` rule B4a).
* ``base``: the fork base, a ``MatchState`` clone with a plain-match config (:func:`fork_base`: the client-only
  fields cleared). The finders' forks ("the future analysis": rush vulnerabilities on both sides, kills, fixes)
  start from it, and it is read only through the two B4a gateways ``opponent.interval_belief.belief_from_match`` /
  ``audit_from_match``, which scrub what a player cannot see (the opponent's cash replaced by the belief's bound,
  the hidden queue dropped, ...). None: no fork base (a player that acts on ``obs`` alone).

Once per match the decision side also gets the match header ``match.match.match_info(ms, gd, slot)`` (map, rules,
both loadouts) at ``reset``; it is static, so it is not part of the per-decision state. Derived quantities are not
state fields: the opponent's cash estimate (``belief.OpponentBelief.cash_est``), its income bound, our pending
purchases' cost (``players.scripted`` ``_Pending``) are computed by the decision side from the Observations it saw.

The decision side never knows which source built the state (there is no ``source`` field on purpose): the same
Decider runs the harness's matches on simulator states and the live loop on memory states
(``tests/live/test_decider.py``: one feed through both paths, equal records). ``tests/live/test_state.py`` builds
both from the recorded E10 match 1 trace at the same position and compares them field by field.

**Field table** (:data:`STATE_FIELDS`, path -> meaning, memory source, simulator source). Coordinates are side-local
map units (240 x 320) of the board's own side; times in seconds; ticks at 60 per second.

* ``player``: the observer's slot (memory: the client's local slot, ``LiveContext.local_slot``; sim: the player index).
* ``tick`` / ``round`` / ``round_phase`` / ``next_round_in`` / ``next_income_in``: the frame's tick (CGame tick minus
  the trace offset) / round manager / the v6 round-ended flag CGame+0xe17 (approximated before v6) / the round-start
  timers / our income timer; sim: ``MatchState.tick`` and the round / player state.
* ``time``: the frame clock CGameProfile+0x28; sim: ``PlayerState.game_time`` (they differ by design: the replay
  starts its clock at its own first tick).
* ``me.cash`` / ``me.income`` / ``me.lives`` / ``me.powers`` / ``me.loadout_towers``: our profile and power trackers,
  the match config's loadout (exact from memory).
* ``opponent.cash`` / ``opponent.income``: ``NET_SYNCED``, the value of the last ``CGameNetTickMessage`` (2 s
  cadence) as our client's mirror holds it; sim: ``PlayerState.synced_opponent_*`` posted on the sim's own 2 s cadence
  (equal only where the v6 nettick hook record exists, ``Importer.net_exact``). ``opponent.lives``: the event-9
  value the mirror holds. ``opponent.powers`` / ``opponent.loadout_towers``: the mirror's trackers / the config.
* ``my_board.towers`` / ``opponent_board.towers``: CBaseTower records (type, x, y, tiers p1 / p2, targeting, ability
  timers, sell value; the opponent's through the mirror, exact up to the network latency); ``angle`` differs by
  design (memory: the game's facing; sim: its own heading).
* ``my_board.bloons`` / ``opponent_board.bloons``: the bloon records (type, camo, regrow, position, route, distance,
  health).
* ``my_board.incoming_sends``: the opponent's waves queued on our field (our own authoritative queue).
  ``opponent_board.incoming_sends``: memory: the mirror's queue (a send is on it from its purchase); sim: our sends
  queued on their field plus the ones in flight.
* ``own_field_sends``: the opponent's waves seen on our track (``observation.own_field_sends``, the same code on both).
* ``send_menu``: prices and unlocks, computed by ``match.sends.quote`` from the state and the game data (both).
* ``events``: memory: the importer's synthesised events (``live.gate.SYNTH_EVENTS``: round_started, tower_placed /
  upgraded / sold, targeting_changed, power_activated, send_queued / started, lives_lost); sim: every engine event.
* **live-only semantics** (:data:`LIVE_ONLY`): ``action_results`` come from the enactor (``MemoryFeed.note_results``:
  our actions' verified outcome), not from memory. **sim-only** (:data:`SIM_ONLY`): ``my_board.collectables`` /
  ``opponent_board.collectables`` (not imported: the recorder does not record value / expiry; always ``()`` live),
  ``match_over`` / ``winner`` (the importer builds no ``MatchResult``: False / None live; the live run ends on the
  game-over frame, ``live.run.RunFeed``).

Beside the state, never inside it: the feed's ``ObservationAges`` (the opponent cash's age in ticks) and the frame
times, which the loop uses for its deadlines and latency rows.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass, replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.config import VisibilityConfig
    from bloonsim.match.observation import Observation
    from bloonsim.match.state import MatchState


@dataclass(frozen=True, slots=True)
class GameState:
    """One decision's input (module docstring): the Observation and the fork base."""

    obs: "Observation"
    base: "MatchState | None" = None

    @property
    def tick(self) -> int:
        return int(self.obs.tick)


# ------------------------------------------------------------------------------------------------------------------
# the fork base
# ------------------------------------------------------------------------------------------------------------------
#: ``MatchConfig`` fields a fork base must not inherit from the importer's config, and the value they get: the
#: importer models what our client sees (a guest's view: ``local_slot``; a Battles TV spectator: ``spectator``; a
#: Sandbox lobby: ``sandbox``), but a think's fork simulates both fields authoritatively from the belief state, as a
#: plain lockstep match (and the native engine refuses all three configs: ``Match._full_tick``, ``fast.rollout``).
CLIENT_ONLY_FIELDS: dict[str, Any] = {"spectator": False, "sandbox": False, "local_slot": None}


def fork_overrides(config: Any) -> dict[str, Any]:
    """The ``MatchConfig`` replacements that make ``config`` a fork base's config (:data:`CLIENT_ONLY_FIELDS` that
    differ from their plain-match value; empty for a plain match)."""
    return {k: v for k, v in CLIENT_ONLY_FIELDS.items() if hasattr(config, k) and getattr(config, k) != v}


def _plain(fork: Any, extra: dict[str, Any] | None) -> Any:
    over = {**fork_overrides(fork.config), **(extra or {})}
    if over:
        fork.config = replace(fork.config, **over)
    return fork


def fork_base(importer: Any, extra: dict[str, Any] | None = None) -> Any:
    """``importer.fork()`` with the plain-match config (:func:`fork_overrides`, then ``extra``): the one place the
    live layer derives a think's fork base (dispatch and warm-up)."""
    return _plain(importer.fork(), extra)


# ------------------------------------------------------------------------------------------------------------------
# the two builders
# ------------------------------------------------------------------------------------------------------------------
def _memory_vis() -> "VisibilityConfig":
    from bloonsim.live.memobs import memory_visibility

    return memory_visibility()


def _his_abilities(ms: Any, gd: Any, side: int, towers: Any) -> Any:
    """[W2 belief fix 5] The opponent's ``TowerView.ability_ready`` from his towers' own weapon state (the importer
    writes both slots' weapon phase / timer: ``Importer._weapon_runtime``), as ours (``abilities.ability_status``)."""
    if towers is None:
        return None
    from bloonsim.engine.abilities import ability_status

    out = []
    side_towers = ms.sides[side].towers
    for tv in towers:
        t = side_towers.get(tv.id)
        ready: tuple[tuple[int, float], ...] = ()
        if t is not None and tv.kind == "tower":
            try:
                ready = tuple((int(s), float(v)) for s, v in ability_status(ms, gd, t))
            except Exception:  # noqa: BLE001 - a tower the data cannot resolve: no abilities listed
                ready = ()
        out.append(replace(tv, ability_ready=ready))
    return tuple(out)


def memory_observation(importer: Any, player: int, since_tick: int) -> "Observation":
    """The live Observation of ``player`` (``build_observation`` on the importer's state, memory visibility) with the
    W2 belief fixes the engine's builder cannot make from a plain ``MatchState``:

    * ``opponent.cash`` = :meth:`Importer.cash_estimate` (the last net tick's value corrected by his purchases,
      sends and sells seen since and the mirror's payouts, fix 3) instead of the raw net-tick value;
    * ``opponent_board.towers[*].ability_ready`` from his towers' weapon state (fix 5; the builder lists None)."""
    from bloonsim.match.observation import build_observation, with_flight_paths

    obs = with_flight_paths(build_observation(importer.ms, importer.gd, int(player), _memory_vis(), int(since_tick)),
                            importer.ms)
    opp = 1 - int(player)
    est = getattr(importer, "cash_estimate", None)
    changes: dict[str, Any] = {}
    if callable(est) and obs.opponent.cash is not None and importer.net_seen[opp] is not None:
        changes["opponent"] = replace(obs.opponent, cash=float(est(opp)))
    ob = obs.opponent_board
    if ob.towers is not None:
        changes["opponent_board"] = replace(ob, towers=_his_abilities(importer.ms, importer.gd, opp, ob.towers))
    return replace(obs, **changes) if changes else obs


def state_from_importer(importer: Any, player: int, since_tick: int, *, fork_config: dict[str, Any] | None = None,
                        base: bool = True) -> GameState:
    """The memory state: the Observation of ``player`` on the importer's ``MatchState`` (``VisibilityConfig
    .memory()``, :func:`memory_observation`) and, with ``base``, its fork base (:func:`fork_base` with
    ``fork_config``)."""
    obs = memory_observation(importer, int(player), int(since_tick))
    return GameState(obs, fork_base(importer, fork_config) if base else None)


def state_from_sim(ms: "MatchState", gd: "GameData", player: int, since_tick: int, *,
                   visibility: "VisibilityConfig | None" = None, fork_config: dict[str, Any] | None = None,
                   base: bool = True) -> GameState:
    """The simulator state: the same builder on a simulator ``MatchState`` (``visibility`` default
    ``VisibilityConfig.memory()``, the harness's own default since 2026-10-19) and, with ``base``, a clone of it with
    the plain-match config (the harness binds the match itself; a clone is what a decision may fork from)."""
    from bloonsim.match.observation import build_observation, with_flight_paths
    from bloonsim.match.snapshot import clone_state

    vis = visibility if visibility is not None else _memory_vis()
    obs = with_flight_paths(build_observation(ms, gd, int(player), vis, int(since_tick)), ms)
    return GameState(obs, _plain(clone_state(ms, drop_events=True), fork_config) if base else None)


# ------------------------------------------------------------------------------------------------------------------
# the field table
# ------------------------------------------------------------------------------------------------------------------
_EXACT = "exact"
#: path -> (meaning, memory source, simulator source); the module docstring has the same table in prose
STATE_FIELDS: dict[str, tuple[str, str, str]] = {
    "player": ("observer slot", "LiveContext.local_slot", "player index"),
    "tick": ("engine tick", "frame tick - trace offset", "MatchState.tick"),
    "time": ("observer's game clock (s)", "CGameProfile+0x28", "PlayerState.game_time"),
    "round": ("current round", "round manager (frame round)", "RoundState.current"),
    "round_phase": ("PRE_GAME / ROUND / BETWEEN / OVER", "CGame+0xe17 round-ended flag (v6; approximated before)",
                    "round flags + MatchResult"),
    "next_round_in": ("s to the next round start", "recorded round-start timers", "round timers"),
    "next_income_in": ("s to our next payout", "our income timer", "PlayerState.income_timer"),
    "me.cash": ("our cash", "profile cash", "PlayerState.cash"),
    "me.income": ("our income per payout", "profile income", "PlayerState.income"),
    "me.lives": ("our lives", "profile lives", "PlayerState.lives"),
    "me.powers": ("our powers (uses left, ready in s)", "power trackers", "PlayerState.powers"),
    "me.loadout_towers": ("our tower loadout", "match config loadout", "MatchConfig.loadouts"),
    "opponent.cash": ("their cash, last net tick", "mirror NET_SYNCED (2 s)", "synced_opponent_cash"),
    "opponent.income": ("their income, last net tick", "mirror NET_SYNCED (2 s)", "synced_opponent_income"),
    "opponent.lives": ("their lives", "mirror event 9", "synced_opponent_lives / lives"),
    "opponent.powers": ("their power trackers", "mirror trackers", "PlayerState.powers"),
    "opponent.loadout_towers": ("their tower loadout", "match config loadout", "MatchConfig.loadouts"),
    "my_board.map_side": ("our side of the map (left / right)", "SideState.map_side (config)", "SideState.map_side"),
    "opponent_board.map_side": ("their side of the map", "SideState.map_side (config)", "SideState.map_side"),
    "my_board.towers": ("our towers: type, x, y, p1, p2, targeting, abilities, sell value", "CBaseTower records",
                        "SideState.towers"),
    "my_board.bloons": ("bloons on our track", "bloon records", "SideState bloons"),
    "my_board.collectables": ("pickups on our side", "not imported (always ())", "SideState collectables"),
    "my_board.incoming_sends": ("their waves queued on our field", "our send queue", "spawner.send_queue"),
    "opponent_board.towers": ("their towers", "mirror CBaseTower records", "SideState.towers"),
    "opponent_board.bloons": ("bloons on their track", "mirror bloon records", "SideState bloons"),
    "opponent_board.collectables": ("pickups on their side", "not imported (always ())", "SideState collectables"),
    "opponent_board.incoming_sends": ("our waves against them", "mirror queue (from purchase)",
                                      "their queue + our sends in flight"),
    "own_field_sends": ("their waves seen on our track", "observation.own_field_sends", "observation.own_field_sends"),
    "send_menu": ("send prices / unlocks", "match.sends.quote", "match.sends.quote"),
    "events": ("events since the previous decision", "importer-synthesised kinds only", "every engine event"),
    "action_results": ("our actions' outcomes", "the enactor (MemoryFeed.note_results)", "engine results"),
    "match_over": ("game over", "never (False; the run ends on the game-over frame)", "MatchResult"),
    "winner": ("winner slot", "never (None)", "MatchResult.winner"),
}

#: the meaning of these differs live: the enactor's verified results, not memory
LIVE_ONLY: frozenset[str] = frozenset({"action_results"})
#: never filled from memory (empty / False / None live)
SIM_ONLY: frozenset[str] = frozenset({"my_board.collectables", "opponent_board.collectables", "match_over",
                                      "winner"})
#: filled from both, equal only up to a documented cause (``live.gate.DOCUMENTED``): the clock, the net-tick phase,
#: the round flag before v6, the mirror's queue, the event kinds the importer synthesises
DIFFERS: frozenset[str] = frozenset({"time", "opponent.cash", "opponent.income", "opponent_board.incoming_sends",
                                     "events", "round_phase", "next_round_in"})


def fields_from_memory() -> frozenset[str]:
    """The state fields memory fills (every field but :data:`SIM_ONLY`; :data:`LIVE_ONLY` filled by the enactor)."""
    return frozenset(STATE_FIELDS) - SIM_ONLY


def fields_from_sim() -> frozenset[str]:
    """The state fields the simulator fills (all of them)."""
    return frozenset(STATE_FIELDS)


def fields_equal_by_source() -> frozenset[str]:
    """The fields both sources fill with the same value at the same position (the conformance test's set)."""
    return fields_from_memory() & fields_from_sim() - LIVE_ONLY - DIFFERS


def field_paths(obs: Any) -> list[str]:
    """The Observation's field paths at the table's depth (top level; ``me`` / ``opponent`` / the boards one level
    down): what :data:`STATE_FIELDS` must name exactly."""
    out: list[str] = []
    for f in fields(obs):
        v = getattr(obs, f.name)
        if is_dataclass(v) and f.name in ("me", "opponent", "my_board", "opponent_board"):
            out += [f"{f.name}.{g.name}" for g in fields(v) if g.name not in ("index", "side")]
        else:
            out.append(f.name)
    return out


def get_path(obs: Any, path: str) -> Any:
    v = obs
    for part in path.split("."):
        v = getattr(v, part)
    return v


def field_presence(obs: Any) -> dict[str, bool]:
    """Per :func:`field_paths` path: the value is known (not None). Two states of the same position from the two
    sources have the same presence (a hidden value is None on both)."""
    return {p: get_path(obs, p) is not None for p in field_paths(obs)}


__all__ = ["CLIENT_ONLY_FIELDS", "DIFFERS", "GameState", "LIVE_ONLY", "SIM_ONLY", "STATE_FIELDS", "field_paths",
           "field_presence", "fields_equal_by_source", "fields_from_memory", "fields_from_sim", "fork_base",
           "fork_overrides", "get_path", "state_from_importer", "state_from_sim"]
