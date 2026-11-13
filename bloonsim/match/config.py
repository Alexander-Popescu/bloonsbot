"""Match configuration: map, sides, loadouts, seed, rules, unknowns, visibility.  [WS0 contract]

Validation against GameData (loadout legality, forced powers, map existence) is implemented by WS5 in
``match.match.validate_config``. These types only carry the values.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field

from bloonsim.constants import DEFAULT_MODE, DEFAULT_RULESET
from bloonsim.unknowns import UnknownsConfig


@dataclass(frozen=True, slots=True)
class Loadout:
    towers: tuple[str, ...]  # tower TypeNames, SelectableTowerCount (3) [+ 1 with MatchConfig.lottery_tower]
    powers: tuple[str, ...] = ()  # empty -> RulesInfo.forced_powers (Boosts Only)


class Visibility(enum.Enum):
    EXACT = "exact"
    HIDDEN = "hidden"
    #: The value as of the last CGameNetTickMessage (every 2.0 s, ES §1.3). This is what the client's mirror of
    #: the opponent holds; whether the HUD displays it is UNKNOWN.
    NET_SYNCED = "net_synced"


@dataclass(frozen=True, slots=True)
class VisibilityConfig:
    """What an Observation reveals beyond the observer's own state (ARCHITECTURE §10).

    Defaults are conservative. UNKNOWN items are HIDDEN until open question #1 (doc removed 2026-11-06) is answered;
    the opponent's lives are EXACT (the HUD shows both lives bars; verify in-game).
    The client does *hold* the opponent's cash and income (2 s sync); a bot that reads memory instead of the screen
    would use ``NET_SYNCED``.
    """

    opponent_cash: Visibility = Visibility.HIDDEN  # UNKNOWN whether displayed; NET_SYNCED is what the client holds
    opponent_income: Visibility = Visibility.HIDDEN  # same
    #: shown in the client HUD (both players' lives bars); verify in-game. The decision layer reads the opponent's
    #: lives only from here (docs/review/strategic_review_2.md §2.3)
    opponent_lives: Visibility = Visibility.EXACT
    opponent_towers: Visibility = Visibility.EXACT  # assumed: both halves on screen; verify
    opponent_tower_targeting: Visibility = Visibility.HIDDEN  # UNKNOWN
    opponent_bloons: Visibility = Visibility.EXACT  # assumed: both halves on screen; verify
    opponent_send_queue: Visibility = Visibility.HIDDEN  # UNKNOWN
    opponent_power_activations: Visibility = Visibility.EXACT  # banners exist; side UNVERIFIED (powers.md §9)
    #: activations show as banners (above), cooldowns are not displayed: a player derives them from the activations
    #: and the known cooldown rules (economy.opponent_ledger.OpponentModel.power_trackers)
    opponent_power_state: Visibility = Visibility.HIDDEN
    opponent_loadout: Visibility = Visibility.HIDDEN  # LobbyRules.ShouldShowOpponentsTowers false (meaning inferred)
    opponent_collectables: Visibility = Visibility.HIDDEN  # UNKNOWN
    bloon_health: Visibility = Visibility.HIDDEN  # game shows damage-state sprites only

    @classmethod
    def conservative(cls) -> "VisibilityConfig":
        return cls()

    @classmethod
    def full(cls) -> "VisibilityConfig":
        """Everything visible (debugging, training oracles). Never the default for a player."""
        return cls(**{name: Visibility.EXACT for name in cls.__dataclass_fields__})

    @classmethod
    def memory(cls) -> "VisibilityConfig":
        """[live] What the live bot reads from the client's memory (``bloonsim.live``, docs/io/LIVE_MEMORY.md): the
        client's own field exactly, the opponent's field as its mirror holds it (towers, targeting, bloons with
        health, power trackers, loadout, collectables: exact up to the network latency of the commands that drive
        the mirror), the opponent's sends queued on our field (our own authoritative queue), and the opponent's cash
        and income as of the last ``CGameNetTickMessage`` (2.0 s cadence, ES §1.3). Lives are the event-9 value the
        mirror holds (exact up to latency), so they stay EXACT like the boards."""
        return cls(opponent_cash=Visibility.NET_SYNCED, opponent_income=Visibility.NET_SYNCED,
                   opponent_lives=Visibility.EXACT, opponent_towers=Visibility.EXACT,
                   opponent_tower_targeting=Visibility.EXACT, opponent_bloons=Visibility.EXACT,
                   opponent_send_queue=Visibility.EXACT, opponent_power_activations=Visibility.EXACT,
                   opponent_power_state=Visibility.EXACT, opponent_loadout=Visibility.EXACT,
                   opponent_collectables=Visibility.EXACT, bloon_health=Visibility.EXACT)


#: the visibility of evaluation matches (bloonsim/eval harness, decision/arena.py, tools/evaluate.py,
#: tools/diagnose_*.py; all archived at archive/eval_harness/): "memory" (default since 2026-10-19: the live bot reads the opponent's cash, income and send
#: queue from the client's memory, so the harness measures it the way it plays), "hidden" (the screen-only view of
#: ``VisibilityConfig()``: the comparisons before that date), "full" (debugging)
VISIBILITY_PRESETS = ("memory", "hidden", "full")
HARNESS_VISIBILITY = "memory"


def visibility_preset(name: str | None = None) -> tuple[VisibilityConfig, VisibilityConfig]:
    """Both players' :class:`VisibilityConfig` for a preset name (:data:`VISIBILITY_PRESETS`; None = the harness
    default :data:`HARNESS_VISIBILITY`)."""
    name = name or HARNESS_VISIBILITY
    if name == "memory":
        v = VisibilityConfig.memory()
    elif name == "hidden":
        v = VisibilityConfig()
    elif name == "full":
        v = VisibilityConfig.full()
    else:
        raise ValueError(f"unknown visibility {name!r} (one of {VISIBILITY_PRESETS})")
    return (v, v)


@dataclass(frozen=True, slots=True)
class MatchConfig:
    map_name: str  # LevelDefinitions directory name, e.g. "park"
    loadouts: tuple[Loadout, Loadout]
    seed: int = 0
    #: map side of player 0 and player 1 (player 0's side default from UnknownsConfig.player0_side)
    map_sides: tuple[str, str] = ("left", "right")
    mode: str = DEFAULT_MODE
    ruleset: str = DEFAULT_RULESET
    unknowns: UnknownsConfig = field(default_factory=UnknownsConfig)
    #: per-player visibility (index = observing player)
    visibility: tuple[VisibilityConfig, VisibilityConfig] = (VisibilityConfig(), VisibilityConfig())
    #: optional training limits; None = play until a player has no lives
    max_round: int | None = None
    max_ticks: int | None = None
    #: data fingerprint the config was created for (checked by replays); "" = any
    data_fingerprint: str = ""
    #: [sandbox] Sandbox-mode special case for comparing real Sandbox traces (``bloonsim.trace.diff --mode Sandbox``),
    #: deliberately NOT a model of the game's Sandbox HUD: any number of tower types in a loadout, placements and
    #: upgrades never blocked on cash (cash may go negative; the diff does not compare cash/income), no natural rounds
    #: (round 0 forever), lives stop at 0 without ending the game, and ``SandboxSpawn`` puts one bloon on the
    #: player's own track (``CSandboxHud::SendBloons`` @0x10035a4fa: ``CBloonManager::Add(b, sent=true)``). Off in
    #: every normal match.
    sandbox: bool = field(default=False, metadata={"digest": "unless_default"})
    #: The lobby's random-roll ("lottery") tower slot was used: a loadout may hold ``SelectableTowerCount + 1``
    #: towers (the last one being the rolled tower). Legal only when the merged ``LobbyRules.CanRollLottery`` is
    #: true (``RulesInfo.can_roll_lottery``); ``validate_config`` rejects it otherwise. The game records no ruleset
    #: name and no roll flag, only the final loadout (SGameSetup+0x70), so ``bloonsim.trace.setup`` sets this when a
    #: recorded loadout is longer than SelectableTowerCount. Off by default: 3-tower loadouts.
    lottery_tower: bool = field(default=False, metadata={"digest": "unless_default"})
    #: [spectator] Both fields are mirrors (``eSimulationType`` 1 on both CGames: a Battles TV spectator, CGameScreen
    #: +0x1070 == -1; ES §1.3), for replaying spectating traces (``bloonsim.trace.diff``). What a mirror does not
    #: compute locally comes from inputs derived from the trace instead:
    #: * round flow: no round-1 timer and no host scheduling (fail-safe, +4.5 / +4.0 / +2.0 s); a round starts on both
    #:   fields when a ``HostStartRound`` input says so (the spectator's own timer firing: ``CGameScreen::StartRound``
    #:   @0x1004d2ca1-0x1004d2cb4 skips the fail-safe timer, the round seed and ReSeedTowers when +0x1070 != 0);
    #: * tower reseed: ``HostRoundScheduled`` (an ``SHostStartingARound`` arriving: ``HandleHostStartingARound``
    #:   @0x1004dbe0f calls ReSeedTowers on every arrival when +0x1070 != 0);
    #: * lives: leaks and lives gifts change nothing (``CGame::ApplyPlayerDamage`` returns at 0x100216e95 for type 1;
    #:   ``CGame::HandleEvent(CGiveLivesEvent)`` 0x100217df1 ignores type 1); ``SetLives`` (network event 9,
    #:   @0x10021d242) sets them.
    #: Per-field round completion (CRoundEndedEvent, ``CGame::ProcessGame`` 0x1002147de, not gated by the type) stays
    #: local. Off in every normal match (the sim's fields are authoritative).
    spectator: bool = field(default=False, metadata={"digest": "unless_default"})
    #: [client] One player client's view of an online match (``bloonsim.trace.diff`` on a private-match recording,
    #: ROADMAP A5): ``local_slot`` is the recording client's own, authoritative field (``eSimulationType`` 0: cash,
    #: income, lives, sends, powers computed), the other slot its mirror of the opponent (type 1: the opponent's
    #: network commands, ``SetCash`` / ``SetLives`` copies, upgrade RNGs from event 17, no leaks). When the local
    #: slot is not the host (``UnknownsConfig.host_slot``, slot 0) the client is the **guest**: it adds its own round-1
    #: timer (StartGame) but schedules nothing; every later round-start timer is the host's ``SHostStartingARound``
    #: converted by latency (``HostRoundScheduled(round, threshold)``: ``AddTimer`` + ReSeedTowers), and its
    #: ``StartRound`` skips the fail-safe, the round seed and ReSeedTowers like a spectator's. Its own sends enter
    #: the mirror's queue in the purchase tick (``SendBloonWave(sendNet=1)``) and are queue-checked against that
    #: mirror. None = lockstep (both fields authoritative, the default); exclusive with ``spectator``.
    local_slot: int | None = field(default=None, metadata={"digest": "unless_default"})
    #: [client-rc] A host client (``local_slot`` == the host slot) whose guest round completions are inputs
    #: (``actions.OpponentRoundComplete``, read from the recorded timer list by ``trace.inputs.derive_actions``): the
    #: host's mirror of the guest field then posts no ``round_complete`` of its own (the mirror lags the guest's own
    #: field by the guest's command transit, so its clear is not the guest's). Off everywhere else.
    recorded_opponent_rounds: bool = field(default=False, metadata={"digest": "unless_default"})
    #: [seeds] A record replayed on both seats (a league / audit **base game**: every input from the record, no bot):
    #: ``PlaceTower.rng_state`` (the owner's tower RNG of the build, replay event 15) is applied on an authoritative
    #: field too, as on a mirror (``match.match._do_place``), so the randomness of the recorded towers is the game's.
    #: The round-factory seed of the record's ``HostStartingARound`` messages is applied by the driver
    #: (``league.validity.apply_round_seed``). Off in every game with a bot or a reacting seat (their own RNG).
    recorded_seeds: bool = field(default=False, metadata={"digest": "unless_default"})
    #: [rc-transit] The guest field's round-complete message (``SOpponentRoundComplete``, event 14) reaches the host
    #: this many ticks after the guest's field clears (``match.rounds.complete_round``; the records show the relay and
    #: the two clients' clock offset together: median 10 ticks over the 89 ZOMG records). 0 = one
    #: ``UnknownsConfig.network_latency_s`` (the next tick with latency 0). The league / ladder set
    #: ``league.paths.ROUND_COMPLETE_TRANSIT_TICKS`` in bot games; base games impose the record's round starts.
    round_complete_transit_ticks: int = field(default=0, metadata={"digest": "unless_default"})
    #: [dec-aim] Hand-aimed towers (ManualPassive Dartling Gun, ManualActive Mortar). In the real game the player
    #: aims them by hand (the pointer / a ground target); a tower nobody aimed keeps its placement default and fires
    #: at (x + 1, y) (Dartling) or (x, y - 1) (Mortar) forever. ``"auto"`` (default): the **bot's aim policy stand-in**,
    #: not real-game behaviour: a manual-mode tower that no ``SetAimPoint`` ever aimed is re-aimed at every shot
    #: (``engine.weapons.auto_aim_point``: the first bloon within the firing weapon's range, else the reachable
    #: track point furthest along the track), so every simulated player aims like a human; the live game gets the
    #: same point through ``bloonsim.live.aim.aim_policy``. A tower aimed once by ``SetAimPoint`` keeps its explicit
    #: aim (recorded pro inputs replay unchanged). ``"off"``: the real game's default only (real-trace replays and
    #: verification: ``bloonsim.trace``); Python engine only (``bloonsim.fast.bridge.config_reason``). [d9-aims]
    #: ``SetAimPoint`` marks the tower (``flags["hand_aimed"]``) under both settings, so a fork base switched from
    #: an "off" replay to "auto" (``trace.humanpos.FORK_CONFIG``) keeps every recorded aim.
    hand_aim: str = field(default="auto", metadata={"digest": "unless_default"})
    #: [perf] engine core: "py" (reference) | "cpp" (C++ hot loops) | "cpp_full" (whole ticks in C++ while the state
    #: is supported, ``bloonsim.fast``) | None = BLOONSIM_CORE / cpp when built
    #: (``bloonsim.core``). It never changes results, so it is excluded from equality and from the state digest.
    core: str | None = field(default=None, compare=False, metadata={"digest": False})
