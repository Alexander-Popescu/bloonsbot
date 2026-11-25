"""A harness opponent that replays one recorded pro player's inputs, open loop (the ``pro`` spec of
:mod:`bloonsim.eval.harness`).

The yardstick ``br`` searches for kills against the bot; pro openings are built for human play and lose to it
(pro paired results, doc removed 2026-11-06). :class:`ProReplayPlayer` is the second yardstick: one slot of a
recorded pro match (``bloonsim.trace.dataset``: ``matches.jsonl`` + ``inputs/<id>.json``, both players' inputs) plays
its recorded inputs at their recorded ticks against the bot, so the question is whether the bot's economy and
defence hold against a real pro's send schedule and build.

What is reproduced and what is not
----------------------------------

* The slot's **inputs**, under the record's rules (mode / ruleset, unless the harness's ``--mode`` / ``--ruleset``
  override them) with the record's loadout (its three towers, its recorded powers; a lottery tower is dropped and the
  engine refuses its placements: ``refused_by["not_in_loadout"]``). The rest of the match configuration is the
  harness's own (map sides, visibility preset, no lottery tower); the record's lives / cash samples and round timers
  are not reproduced (the sim's own economy runs), and the pro plays the map side it was recorded on (placements are side-local and the two sides' masks differ:
  the harness picks a candidate on the game's side, or swaps the map sides).
* The inputs are loaded with :func:`bloonsim.trace.dataset.load_inputs`, the loader ``trace.propos.replay_record``
  plays: engine ticks (the record's ``tick_offset`` already applied: it maps the record's own tick fields, the
  ``actions`` / ``series`` rows, to engine ticks; the inputs file holds engine ticks), placement-ordinal tower refs.
  Mirror inputs (``dataset.MIRROR_TYPES``: SetCash, SetLives, ...) and tracker-only power uses are not inputs of the
  player and are skipped; so are the recorded banana pulls (``CollectAt`` / ``HoverCollect``, tied to the recorded
  pickups' positions) when ``collect`` is on: the player then clicks its own settled pickups (its own board only).
* Open loop: it never reads the opponent's board, cash or sends. It reads only its own cash, its own towers, the
  send menu and its own action results.

Rules (``act`` at every observation; the harness drives it every tick with no reaction delay unless ``jitter``):

* (a) refs: a tower ref ``-(k+1)`` (``tower_id`` / ``target_tower_id``) is the sim id of the slot's k-th recorded
  placement once it was accepted: the id comes from the placement's ``ActionResult.info["tower_id"]``, else from the
  own board (the new own tower of that type at that spot). An action whose placement is still open waits; one whose
  placement was dropped or refused is dropped (``dropped_by["ref"]``);
* (b) cash: a purchase (placement, upgrade, send) whose estimated price (base x PriceModifier with the round price
  term, rounded to 5; the send menu's price for sends) exceeds the cash left (own cash minus what the player has
  submitted and not seen a result for) waits, and is submitted at the first later tick it fits; after
  ``max_defer_ticks`` (default 10 s) of waiting it is dropped (``dropped_by["cash"]``); a send still locked waits the
  same way (``"locked"``). A purchase the engine refuses as ``insufficient_cash`` / ``send_locked`` (the estimate was
  low) waits again under the same cap. Purchases are not blocking: a later cheaper action may go first;
* (c) a ``SendBloons`` refused as ``queue_full`` (seen in the player's own ``Observation.action_results``) is
  submitted again on the following ticks until ``queue_retry_ticks`` (``trace.propos.QUEUE_RETRY_TICKS``) after its
  first submission, then counted refused; [power-stamp] a recorded cross-field ``ActivatePower`` (split, rule (k))
  refused as ``power_not_ready`` / ``power_locked`` likewise, up to ``power_retry_ticks`` (:data:`POWER_RETRY_TICKS`);
* (d) ``ActivatePower`` passes through when the power is in ``MatchInfo.my_powers``, else it is dropped
  (``dropped_by["power"]``);
* (e) open loop, by design;
* (f) per-tower order: an ability, a bank withdrawal, a targeting mode beyond First / Last / Close / Strong or a
  flight mode on tower k waits while an earlier upgrade of k is still waiting (or has no result yet): the upgrade
  may grant the ability slot / mode it uses (pro replay fidelity results, doc removed 2026-11-06); it waits
  under the same cap (``dropped_by["order"]``). A bank withdrawal on a tower that already is a bank (Banana Farm
  path index 1 tier 3, Monkey Bank, applied) does not wait behind an upgrade of k that is only waiting for cash ((j):
  the pro empties the bank and buys its upgrade in one sample; the inferred withdrawal is stamped after the upgrade
  and pays for it), only behind one submitted with no result yet or held for another reason. On a tower not a bank
  yet it waits as before (a withdrawal there pays 0 and is used up); ``withdrawals_not_bank`` counts those held so;
* (g) a sale supersedes: when the ``SellTower`` of k is submitted, the earlier inputs on k still waiting (an upgrade
  the pro bought just before selling and the player could not afford here) are dropped (``dropped_by["sold"]``), and
  so is any input on k after the sale was accepted, instead of being refused ``no_such_tower``;
* (h) [sub-ids] a sub-tower ref (``trace.inputs.subtower_ref``: an Engineer sentry's targeting, named by the
  recording's own id) binds to one of the player's own standing sub-towers in recorded-id order
  (:meth:`ProReplayPlayer._bind_sub`); it waits while none fits and is dropped at the cap, or when its bound sentry is
  gone (``dropped_by["subtower"]``);
* (i) [ace-phase] phase-locked Ace re-path (option ``ace_phase``, default on): the Ace's path-button micro is a burst
  of ``TowerCommand flight_path`` presses (presses of one tower at most :data:`ACE_BURST_GAP_TICKS` apart) each time
  the plane reaches the same point of its loop (replay Ace modes results, doc removed 2026-11-06: DUDOAVB
  slot 1, path 0 at about (-57, -45) from the tower, a burst every ~254 ticks). Replayed at the recorded ticks the
  bursts drift out of phase with the sim's plane. The records carry no plane position, so the phase is the sim's:
  the first burst of a series (bursts at most :data:`ACE_SERIES_GAP_TICKS` apart) keeps its recorded tick, and the
  plane's position relative to its tower and its direction there are the series' reference. Each later burst fires,
  as a whole (its presses keep their recorded spacing), at the first tick its own plane passes the reference point
  (within :data:`ACE_LOCK_PX`, flying within 45 degrees of the reference direction) in a window of
  +-:data:`ACE_PHASE_WINDOW_TICKS` around its recorded tick, and not before half the recorded gap after the previous
  burst fired (``phase_locked``); without a pass in the window it fires at the window's end, and without a visible
  plane or reference at its recorded tick (``phase_fallback``). The plane is the own aircraft with the lowest id
  above its tower's id (the list aircraft is created right after its tower), as the Observation has no parent id.
* (j) [withdrawals] the record has none of the owner's bank withdrawals (a spectator never sees one); the inferred
  ones (``trace.withdrawals``, the sidecar ``<dataset>/withdrawals/<id>.json``) are played as the slot's
  ``WithdrawBank`` inputs at their ticks (option ``withdrawals``, default on). The engine withdraws what the bank holds
  here; ``withdrawals_short`` counts those that paid more than ``TOL_ABS`` less than inferred. The inferred
  withdrawal is stamped up to a sample after a bank upgrade the pro bought with it; that upgrade waits for cash and
  the withdrawal goes ahead of it ((f)).
* (k) [send-lag] each recorded ``SendBloons`` is due ``send_lag`` ticks after its recorded tick (option ``send_lag``,
  default 0; the league passes ``league.paths.PRO_SEND_LAG_TICKS``): in the game the bloons reach the other field
  some ticks after the sender's click. The other inputs keep their recorded ticks; the cash, lock and queue rules and
  the defer cap count from the shifted tick (the sender also pays at the shifted tick).
  [recv-tick] with ``send_rtt`` not None (the league passes ``league.paths.PRO_SEND_RTT_TICKS``), an input that
  carries ``tick_recv`` (replay records v7: a send or a cross-field power, its relay time on the receiver's clock) is
  due at ``tick_recv + send_rtt`` instead (``trace.inputs.due_tick``); inputs without it keep the rule above.
  [recv-stale] a ``tick_recv`` :data:`RECV_STALE_TICKS` or more before the stamp (a stalled receiver clock) is ignored.
  [send-split] (option ``split_sends``, default on) a ``SendBloons`` is bought at its recorded tick (the sender's
  click: cash, eco, lock and queue test there; at the shifted tick when that is earlier, the two clients' clocks being
  up to 18 ticks apart) and its wave enters the receiver's queue at the shifted tick + 1, the
  arrival the unsplit rule gave (``SendBloons.transit_ticks``, at least 1). Off: the sender pays at the shifted tick.
  A cross-field power (an ``ActivatePower`` with ``tick_recv``) is split too: used at the sender's click always
  (readiness, uses, lock there, also when the shifted tick is earlier) and its message delivered at the shifted tick
  + 1, at least one tick after the click (``ActivatePower.transit_ticks``).
* (l) [retime] (option ``retime``, default off; the league passes ``league.paths.PRO_PHASE_RETIME``) the recorded
  inputs on the simulator's round clock. At ``reset`` each input gets its record round r (the last round whose recorded
  start, ``record_round_starts``, is at or before its due tick of (k)) and its offset into r; in play it is due at the
  tick the simulator's round r was first observed plus that offset, and not before round r starts here (inputs before
  round 1's recorded start keep their ticks). Order is kept: an input is handed over at max(its due tick, the previous
  input's). Inputs of round r still pending when round r + 1 starts keep their tick (late, as in the record's own long
  rounds). Rules (b)-(k) count from the re-timed tick; the inferred withdrawals and the re-path bursts are re-timed
  the same way. Off wherever the record's round starts are imposed.
* (m) [opp-ref] a power aimed at the opponent's k-th placement (replay records v8: Knock Out,
  ``trace.inputs.opp_ordinal_ref``) resolves against the opponent seat's accepted placements: the replayed seats of
  one match share them (:meth:`bind_match`). It waits while his tower is not placed yet; with no such seat (a bot
  opponent) or his tower refused, dropped or sold it is dropped (``dropped_by["power_no_target"]``); no tower is
  guessed.
* (n) [collects] (option ``recorded_collects``, default on) a record carrying ``collects`` (replay records v9: every
  event-31 pickup of the slot, its tick and the game's collectable ids decoded as (dropping tower's placement
  ordinal, round, index in the round): ``replay.record.collect_events``) replays them and the player clicks none of
  its own: a listed pickup is the index-th pickup the slot's tower of that ordinal drops in that round here
  (``CollectableView.owner_tower``, spawn order); at a recorded collect tick (re-timed like the inputs) the mapped
  pickups are collected exactly (``CollectIds``); one not dropped yet is collected in the tick it appears. Counters
  ``collect_events``, ``collect_ids``, ``collects_done``, ``collects_late``, ``collects_expired`` (the mapped pickup was
  already gone: the mapping is contradicted), ``collects_never_spawned``, ``collects_no_tower``.
  A record without ``collects`` keeps the own clicks above.
* (o) [record-cash] (class attribute ``record_cash``; the reacting seat turns it off) bound to a ``Rollout``
  (:meth:`ProReplayPlayer.bind_match`), before a recorded ``PlaceTower`` / ``UpgradeTower`` / ``SendBloons`` whose record
  action carries ``cash_before`` (matched by recorded tick and type) is first submitted, the seat's cash is set to that
  value, at least the purchase's price (``cash_before`` is the record's ledger model from a <= 2 s old cash sample),
  plus the costs of its submissions still in flight (``Rollout.invalidate``). The seat's money then follows the
  record at every purchase: pickup timing, missed bank withdrawals and lives-driven income cannot make a recorded
  purchase unaffordable. At the same moment each standing bank holds the record's balance of that bank
  (``replay.ledger.Ledger.bank_balance``, the midpoint, :meth:`ProReplayPlayer._set_banks`). Counters ``cash_keyed``
  (purchases with a recorded cash), ``cash_set`` (times the cash was changed), ``cash_set_abs`` (the summed absolute
  change), ``bank_set``, ``bank_set_abs`` (the same for the banks).

Counters (:meth:`ProReplayPlayer.stats`, copied into the game record by the harness): ``actions`` (the slot's playable
inputs), ``submitted``, ``accepted``, ``deferred`` (inputs that waited at least once), ``deferred_done`` (of those,
accepted later), ``dropped`` / ``dropped_by``, ``refused`` / ``refused_by`` (final engine refusals by reason) /
``refused_by_kind`` (by ``<reason>:<input kind>``, :func:`input_kind`; ``refused_by`` is its sum per reason),
``retried`` (queue-full resubmissions), ``skipped`` (recorded banana pulls), ``unplayed`` (inputs not yet due or
still waiting when the match ended), ``phase_locked`` / ``phase_fallback`` ((i): later re-path bursts fired on their
plane's phase / at the window end or the recorded tick), ``withdrawals_inferred`` / ``withdrawals_done`` /
``withdrawals_short`` / ``withdrawals_not_bank`` ((j), (f); only when the slot has inferred withdrawals),
``send_lag`` / ``send_rtt`` / ``sends_lagged`` ((k); only when ``send_lag`` or ``send_rtt`` is on; ``sends_lagged``
counts the inputs played off their recorded tick; ``sends_recv`` the inputs played at ``tick_recv + send_rtt``),
``retimed`` / ``retime_shift_p50`` / ``retime_shift_max`` ((l); only with ``retime``: the inputs whose due tick moved,
the median and the largest (by size) shift in ticks, signed, over the re-timed inputs handed over).
"""

from __future__ import annotations

import bisect
import dataclasses
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.constants import TICK_RATE_HZ
from bloonsim.match import actions as A
from bloonsim.trace.inputs import OPP_REF_BASE, ref_opp_ordinal, ref_subtower

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.observation import Observation
    from bloonsim.players.base import MatchInfo
    from bloonsim.trace.inputs import TimedAction

#: (b) default wait of an action it cannot do yet: 10 s of ticks
MAX_DEFER_S = 10.0
MAX_DEFER_TICKS = int(round(MAX_DEFER_S * TICK_RATE_HZ))
#: (c) the queue-race limit of ``trace.propos.replay_record`` (``propos.QUEUE_RETRY_TICKS``)
QUEUE_RETRY_TICKS = 60
#: (c) [power-stamp] a recorded cross-field power refused as not ready / locked is submitted again on the next ticks
#: up to this many ticks after its first submission. The opponent's stamps (the sender's tick, carried in the
#: message) sit up to one tick early against the sender's use frame: DUAXCUA's third Eco Choke is stamped exactly
#: 1200 ticks after the second and DUEKFFT's Salted Wounds exactly 240 after a Knock Out, while a use resets the
#: float32 tracker / global lock before the tick's update so the game itself needs 1201 / 241 updates (15.0f + 900
#: dt = 29.99977: engine_semantics.md §9.1). 0 = off. [stamp-jitter] 8: a stamp is the sender's game time plus the
#: relay latency of the message minus that of the GT it is read on, so two stamps of one seat differ from the true
#: gap by a few ticks: DUEKCRA seat 1's Jam Packed is stamped 237 ticks after its Budget Bloons, against the 241-update
#: global lock (three refusals at 9470 with 2); the game accepted every recorded use, so the retry covers the jitter.
POWER_RETRY_TICKS = 8
_POWER_RETRY_REASONS = ("power_not_ready", "power_locked")
#: (k) [recv-stale] a ``tick_recv`` this many ticks or more BEFORE the sender's stamp is a stalled receiver clock, not a
#: relay time: the relay cannot deliver a message before it is sent, and the two clients' clocks differ by up to 18
#: ticks. Over the 89 ZOMG probe records (``tick_recv - tick`` of every input carrying it) the bulk lies in
#: [-26, +26]; DUDOASB's sends at 1770 / 1820 / 1872 carry tick_recv 1683 / 1683 / 1733 (-87 / -137 / -139: the
#: receiver's clock stood still) and were bought up to 130 ticks before the click. Such an input is played as one without ``tick_recv`` (its
#: stamp + ``send_lag``).
RECV_STALE_TICKS = 31
#: engine refusals that mean "not yet" (the estimate was low): the action waits again under the defer cap
_RETRY_REASONS = ("insufficient_cash", "send_locked")
#: banana clicks: a pickup that moved less than this since the previous observation has settled
_SETTLE_PX = 0.5
_EXPIRY_MARGIN_S = 1.0
_RECLICK_TICKS = 30
_COLLECT_TYPES = (A.CollectAt, A.HoverCollect)
#: (o) [record-cash] the recorded purchases whose ``cash_before`` sets the seat's cash before they are submitted
_CASH_TYPES = ("PlaceTower", "UpgradeTower", "SendBloons")
#: (n) [collects] a recorded collect of a pickup that left the board here at most this many ticks before is the same
#: pickup taken by the slot's own collector (Monkey Farmer; the clients' clocks differ by up to 18 ticks)
COLLECT_MATCH_TICKS = 20
#: [collects-log] entries kept per kind (late / expired) in ``stats["collect_contradictions"]``
COLLECT_LOG_CAP = 20
#: (i) [ace-phase] presses of one tower's ``flight_path`` at most this far apart form one burst (the recorded micro:
#: 3 presses within ~0.5 s)
ACE_BURST_GAP_TICKS = 45
#: a burst more than this after the previous burst of its tower starts a new series (with its own reference phase)
ACE_SERIES_GAP_TICKS = 900
#: a later burst fires when its plane reaches the reference phase within this many ticks of its recorded tick
ACE_PHASE_WINDOW_TICKS = 120
#: the plane is at the reference phase within this distance of the reference point (relative to its tower) ...
ACE_LOCK_PX = 12.0
#: ... flying within 45 degrees of the reference direction
ACE_LOCK_COS = math.cos(math.radians(45.0))


#: (m) [opp-ref] the live match the replayed seats were last bound to and its seats by slot (one match at a time: the
#: seats of a match bind one after the other before it starts)
_BOUND: dict[str, Any] = {}


#: the input kind of an action type in the ``refused_by`` keys (other types: the type name, lower case)
_KINDS = {"PlaceTower": "place", "UpgradeTower": "upgrade", "SellTower": "sell", "SetTargeting": "targeting",
          "SetAimPoint": "aim", "UseAbility": "ability", "TowerCommand": "command", "SendBloons": "send",
          "ActivatePower": "power", "WithdrawBank": "withdraw", "CollectAt": "collect", "HoverCollect": "hover"}


def input_kind(a: Any) -> str:
    """The short kind of an input (``place``, ``upgrade``, ``targeting``, ``ability``, ``power``, ``send``, ...)."""
    name = type(a).__name__
    return _KINDS.get(name, name.lower())


#: the targeting modes every targeting tower has from tier 0
_BASE_TARGET_MODES = frozenset(("First", "Last", "Close", "Strong"))
_NEVER = 1 << 62


def _after_upgrade(a: Any) -> bool:
    """(f) an input that may need an upgrade of its tower: an ability (every ability slot comes from an upgrade), a
    bank withdrawal, a targeting mode other than the four tier-0 ones, a flight mode. Aim points, aircraft move
    targets / patrols / paths and the tier-0 targeting modes do not wait (they are frequent and need no upgrade)."""
    if isinstance(a, (A.UseAbility, A.WithdrawBank)):
        return True
    if isinstance(a, A.SetTargeting):
        return str(a.mode) not in _BASE_TARGET_MODES
    return isinstance(a, A.TowerCommand) and a.command == "flight_mode"


#: (f) the upgrade that makes a tower a bank: Banana Farm path index 1 ("path 2" in the game files) tier 3, Monkey
#: Bank (``research/towers/banana_farm.md``: its weapon slot 1 becomes ``MonkeyBank.weapon``)
_BANK_TOWER, _BANK_PATH, _BANK_TIER = "BananaFarm", 1, 3


def _is_bank(tv: Any) -> bool:
    """(f) an own tower view that holds a bank (its Monkey Bank upgrade applied)."""
    return tv.type_name == _BANK_TOWER and (tv.p1, tv.p2)[_BANK_PATH] >= _BANK_TIER


def _ref_of(a: Any) -> int | None:
    """The placement ordinal k of an input's ``tower_id`` ordinal ref ``-(k+1)``, else None."""
    tid = getattr(a, "tower_id", None)
    if isinstance(tid, int) and not isinstance(tid, bool) and OPP_REF_BASE < tid < 0:
        return -tid - 1
    return None


def _sub_of(tid: Any) -> int | None:
    """[sub-ids] the recorded sub-tower id of a sub-tower ref (``trace.inputs.subtower_ref``), else None."""
    if isinstance(tid, int) and not isinstance(tid, bool):
        return ref_subtower(tid)
    return None


@dataclass(slots=True)
class _Item:
    """One recorded input of the slot."""

    idx: int
    tick: int
    action: Any
    ordinal: int | None = None  # PlaceTower: the slot's placement ordinal k
    waited: bool = False
    first_submit: int | None = None
    #: (l) [retime] the record round of its due tick (None: not re-timed, ``tick`` is final) and its offset into that
    #: round; while ``rnd`` is set, ``tick`` is the recorded due tick (record clock)
    rnd: int | None = None
    roff: int = 0
    #: (o) [record-cash] the record's ``cash_before`` of this purchase (None: not a purchase, or none recorded)
    cash: float | None = None


@dataclass(slots=True)
class _Series:
    """(i) consecutive re-path bursts of one tower: the reference phase (plane position relative to its tower, unit
    direction), taken at the first burst fired at its recorded tick with the plane in sight."""

    ref_pos: tuple[float, float] | None = None
    ref_dir: tuple[float, float] | None = None


@dataclass(slots=True)
class _Burst:
    """(i) one recorded re-path burst (``flight_path`` presses of one tower)."""

    k: int  # the tower's placement ordinal
    items: list[_Item]
    tick: int  # the recorded tick of its first press
    series: _Series
    prev: "_Burst | None" = None  # the previous burst of the series; None: the series head (recorded tick)
    fired: int | None = None  # the tick its first press was released (a head: its recorded tick)
    locked: bool = False
    at: tuple[float, float] | None = None  # the plane relative to its tower when it fired (report)


@dataclass(slots=True)
class _Sent:
    """A submission without a result yet."""

    item: _Item
    action: Any
    cost: float


class ProReplayPlayer:
    """One recorded pro slot's inputs at their recorded ticks (module docstring). ``actions``: the record's timed
    inputs (both players; only ``slot``'s are played), or ``dataset`` + ``match_id`` to load them at the first
    ``reset``."""

    name = "pro"
    #: (o) [record-cash] before each recorded purchase the seat's cash is set to the record's ``cash_before`` (the
    #: record is the truth for a replayed seat's money); a reacting seat plays its own purchases (False)
    record_cash = True

    def __init__(self, actions: Sequence["TimedAction"] | None = None, slot: int = 0, *, gd: "GameData | None" = None,
                 dataset: str | Path | None = None, match_id: str | None = None,
                 max_defer_ticks: int = MAX_DEFER_TICKS, queue_retry_ticks: int = QUEUE_RETRY_TICKS,
                 collect: bool = True, player_name: str | None = None, rank: int | None = None,
                 side: str | None = None, ace_phase: bool = True, withdrawals: bool = True,
                 send_lag: int = 0, send_rtt: int | None = None, retime: bool = False,
                 split_sends: bool = True, recorded_collects: bool = True,
                 power_retry_ticks: int = POWER_RETRY_TICKS) -> None:
        if actions is None and (dataset is None or match_id is None):
            raise ValueError("ProReplayPlayer needs the inputs, or a dataset and a match id")
        self._source = None if actions is None else list(actions)
        self.dataset = None if dataset is None else str(dataset)
        self.match_id = match_id
        self.slot = int(slot)
        self.gd = gd
        self.max_defer_ticks = int(max_defer_ticks)
        self.queue_retry_ticks = int(queue_retry_ticks)
        #: (c) [power-stamp] retry window of a recorded cross-field power refused as not ready / locked
        self.power_retry_ticks = max(0, int(power_retry_ticks))
        self.collect = bool(collect)
        self.ace_phase = bool(ace_phase)
        self.withdrawals = bool(withdrawals)
        #: (k) [send-lag] recorded SendBloons inputs are played this many ticks after their recorded tick
        self.send_lag = max(0, int(send_lag))
        #: (k) [recv-tick] inputs with ``tick_recv`` are played at ``tick_recv`` + this; None: ignore ``tick_recv``
        self.send_rtt = None if send_rtt is None else int(send_rtt)
        #: (k) [send-split] a recorded send is bought at its recorded (click) tick and arrives at the shifted tick
        self.split_sends = bool(split_sends)
        #: (n) [collects] the record's pickups (records v9 ``collects``) replayed instead of the player's own clicks
        self.recorded_collects = bool(recorded_collects)
        #: (n) the slot's recorded collects [[tick, [game ids]], ...] (None: not loaded yet; []: none in the record)
        self._rec_collects: list[list[Any]] | None = None
        #: (l) [retime] recorded inputs on the simulator's round clock (needs the record: ``dataset`` + ``match_id``)
        self.retime = bool(retime)
        #: (l) the record's round starts (round -> engine tick), loaded at the first ``reset``
        self._rec_starts: dict[int, int] | None = None
        #: (m) [opp-ref] the match's replayed seats by slot (shared by the seats of one match, :meth:`bind_match`)
        self._peers: dict[int, Any] | None = None
        #: (j) [withdrawals] the inferred withdrawals of the slot: (timed input, inferred amount)
        self._wd: list[tuple["TimedAction", float]] | None = None
        self.player_name = player_name
        self.rank = rank
        self.side = side  # the recorded map side (report only)
        self.name =f"pro:{match_id}/{self.slot}" if match_id else "pro"
        self.player = self.slot
        self._todo: list[_Item] = []
        #: (o) [record-cash] the bound rollout whose state cash is set (None: unbound, or a reacting seat)
        self._cash_r: Any = None
        #: (o) (recorded tick, input type) -> the record's cash_before of the slot's purchases, in record order
        self._rec_cash: dict[tuple[int, str], list[float]] | None = None
        #: (o) the record and its tick offset, and its ledger (``replay.ledger.Ledger``, built at the first sync) whose
        #: bank balances set the seat's banks at each record-cash sync
        self._bank_rec: tuple[dict[str, Any], int] | None = None
        self._ledger: Any = None
        self._init_state()

    @classmethod
    def from_params(cls, p: dict[str, Any], gd: "GameData | None" = None) -> "ProReplayPlayer":
        """The harness factory's construction (``eval.players.build_inner``, kind ``pro``)."""
        return cls(slot=int(p["slot"]), gd=gd, dataset=p["dataset"], match_id=str(p["match_id"]),
                   max_defer_ticks=int(round(float(p.get("max_defer_s", MAX_DEFER_S)) * TICK_RATE_HZ)),
                   queue_retry_ticks=int(p.get("queue_retry_ticks", QUEUE_RETRY_TICKS)),
                   collect=bool(p.get("collect", True)), player_name=p.get("name"), rank=p.get("rank"),
                   side=p.get("side"), ace_phase=bool(int(p.get("ace_phase", 1))),
                   withdrawals=bool(int(p.get("withdrawals", 1))), send_lag=int(p.get("send_lag", 0)),
                   send_rtt=None if p.get("send_rtt") is None else int(p["send_rtt"]),
                   retime=bool(int(p.get("retime", 0))), split_sends=bool(int(p.get("split_sends", 1))),
                   recorded_collects=bool(int(p.get("recorded_collects", 1))),
                   power_retry_ticks=int(p.get("power_retry_ticks", POWER_RETRY_TICKS)))

    def bind_match(self, rollout: Any, slot: int) -> None:
        """(m) [opp-ref] Join the match's table of replayed seats (one per live match: the seats bound to the same
        rollout share it), so a power aimed at the opponent's k-th placement resolves against his accepted
        placements. A seat bound alone (the opponent is a bot) has no table to read: such a power is dropped."""
        self._cash_r = rollout if self.record_cash and hasattr(rollout, "invalidate") else None
        reg = _BOUND
        if reg.get("r") is not rollout:
            reg.clear()
            reg["r"] = rollout  # held so its id is not reused while the registry names it
            reg["peers"] = {}
        self._peers = reg["peers"]
        self._peers[int(slot)] = self

    # ------------------------------------------------------------------------------------------------ setup
    def _init_state(self) -> None:
        self._qi = 0
        self._open: list[_Item] = []
        self._sent: list[_Sent] = []
        #: placement ordinal -> sim tower id (None: dropped / refused); absent: not placed yet
        self._placed: dict[int, int | None] = {}
        #: placement ordinals the player sold (its SellTower accepted)
        self._sold: set[int] = set()
        #: [sub-ids] recorded sub-tower id -> the own sub-tower it is bound to; the own sub-towers standing now
        self._sub_bind: dict[int, int] = {}
        self._subs_alive: frozenset[int] = frozenset()
        #: [sub-ahead] every recorded sub-tower id of the seat's inputs (:meth:`_sub_raws`)
        self._sub_raw_ids: list[int] | None = None
        self._towers: frozenset[str] = frozenset()
        self._powers: frozenset[str] = frozenset()
        self._collect_prev: dict[int, tuple[float, float]] = {}
        self._clicked: dict[int, int] = {}
        #: (n) [collects] the recorded collect events (item.action = the pickup ordinals k), the next one, the own pickup
        #: ids in spawn order and those seen, the wanted (k, due tick) not spawned yet, the counters
        self._cq: list[_Item] = []
        self._cqi = 0
        self._spawned: dict[tuple[int, int, int], int] = {}  # (own tower id, round, index) -> pickup id
        self._drops: dict[tuple[int, int], int] = {}  # (own tower id, round) -> pickups seen so far
        self._seen_ids: set[int] = set()
        #: (n) [collects] pickups dropped by none of the slot's placed towers (an ability's or a sub-tower's: the record
        #: lists them with ordinal None), by round in spawn order, and those already claimed
        self._orphans: dict[int, list[int]] = {}
        self._orphan_used: set[int] = set()
        self._want: list[tuple[Any, int]] = []  # ((ordinal, round, index), due tick)
        self.n_col_events = self.n_col_ids = self.n_col_done = self.n_col_late = self.n_col_expired = 0
        self.n_col_never = self.n_col_no_tower = self.n_col_orphan = 0
        #: [collects-log] the first COLLECT_LOG_CAP late and expired cases, each a dict (kind, tick, due, ordinal,
        #: round, index, pickup, tower, spawned = its spawn tick here, gone = the tick it left the board here)
        self._col_log: list[dict[str, Any]] = []
        self._col_log_n: dict[str, int] = {}
        self._spawn_tick: dict[int, int] = {}  # own pickup id -> the tick it appeared here
        self._alive_prev: set[int] = set()
        self._gone: dict[int, int] = {}  # own pickup id -> the tick it left the board (collected here or expired)
        self.n_col_before = 0        #: (i) [ace-phase] the re-path bursts (heads included, in recorded order), the held bursts' released presses
        #: waiting for their shifted tick, each tracked plane's last (tick, position relative to its tower)
        self._bursts: list[_Burst] = []
        self._sched: list[_Item] = []
        self._air_prev: dict[int, tuple[int, float, float]] = {}
        self._n_actions = 0
        self.n_phase_locked = self.n_phase_fallback = 0
        self.n_submitted = self.n_accepted = self.n_deferred = self.n_deferred_done = 0
        self.n_retried = self.n_skipped = 0
        self.n_cash_keyed = self.n_cash_set = self.n_bank_set = 0
        self.cash_set_abs = self.bank_set_abs = 0.0
        #: (j) inferred withdrawals among the inputs, accepted, and accepted paying less than inferred (the sim's
        #: bank held less: it withdraws what is there)
        self.n_wd = self.n_wd_done = self.n_wd_short = 0
        #: (f) withdrawals (input indices) that waited behind a cash-waiting upgrade of their tower because the tower
        #: was not a bank yet (the old order rule)
        self._wd_not_bank: set[int] = set()
        #: (k) recorded sends whose tick was shifted by ``send_lag``
        self.n_lagged = 0
        #: (k) [recv-tick] recorded inputs played at ``tick_recv + send_rtt`` (they carry ``tick_recv``, send_rtt on)
        self.n_recv = 0
        self._wd_amount: dict[int, float] = {}  # input index -> inferred amount
        #: (l) [retime] the simulator's round starts as observed (round -> first tick seen in it), the highest round
        #: seen, the latest known (sim - record) round start difference (projection of rounds not started yet), the
        #: due tick of the last input handed over (order), the shifts of the re-timed inputs handed over
        self._rstart: dict[int, int] = {}
        self._rmax = 0
        self._shift_last = 0
        self._last_due = -_NEVER
        self._shifts: list[int] = []
        self.n_retimed = 0
        self.dropped_by: Counter[str] = Counter()
        #: [base-replay] (tick, input type, why) of every recorded place / upgrade / sell never played (:meth:`_miss`)
        self.core_misses: list[tuple[int, str, str]] = []
        #: the tick of the current ``act`` call (the observation's)
        self._tnow = 0
        #: final engine refusals keyed ``<reason>:<input kind>`` (:func:`input_kind`); ``stats`` sums them per reason
        self.refused_by: Counter[str] = Counter()

    def _load(self) -> list["TimedAction"]:
        if self._source is None:
            from bloonsim.trace.dataset import load_inputs

            acts, ref = load_inputs(Path(str(self.dataset)), str(self.match_id))
            from bloonsim.trace.inputs import REF_ORDINAL

            if ref != REF_ORDINAL:
                raise ValueError(f"pro record {self.match_id}: inputs with tower refs {ref!r}, not placement ordinals")
            from bloonsim.replay.record import KIND as REPLAY_KIND
            from bloonsim.trace.inputs import fill_aims, fill_heli

            # [aim-fill] a replay record's Dartling cursor between its samples (trace.inputs.AIM_FILL); a trace record's
            # aims are derived from the shots themselves and stay as they are; [heli-fill] the Heli's move_target alike
            kind = (load_records(str(self.dataset)).get(str(self.match_id)) or {}).get("kind")
            self._source = fill_heli(fill_aims(acts)) if kind == REPLAY_KIND else list(acts)
        if self._wd is None:
            self._wd = []
            if self.withdrawals and self.dataset is not None and self.match_id is not None:
                from bloonsim.trace.withdrawals import timed_actions

                self._wd = timed_actions(self.dataset, str(self.match_id), self.slot)
        if self._rec_starts is None:
            self._rec_starts = {}
            if self.retime and self.dataset is not None and self.match_id is not None:
                self._rec_starts = record_round_starts(load_records(str(self.dataset))[str(self.match_id)])
        if self._rec_collects is None:
            self._rec_collects = []
            if self.recorded_collects and self.dataset is not None and self.match_id is not None:
                rec = load_records(str(self.dataset)).get(str(self.match_id)) or {}
                off = int(rec.get("tick_offset") or 0)
                self._rec_collects = [[int(e[0]) - off, [tuple(k) for k in e[2]]]
                                      for e in (rec.get("collects") or {}).get(str(self.slot), []) if len(e) > 2]
        if self._rec_cash is None:
            self._rec_cash = {}
            if self.record_cash and self.dataset is not None and self.match_id is not None:
                rec = load_records(str(self.dataset)).get(str(self.match_id)) or {}
                off = int(rec.get("tick_offset") or 0)
                self._bank_rec = (rec, off)
                for a in rec.get("actions") or ():
                    if (int(a.get("p", -1)) == self.slot and a.get("type") in _CASH_TYPES
                            and a.get("cash_before") is not None):
                        self._rec_cash.setdefault((int(a["tick"]) - off, str(a["type"])), []).append(
                            float(a["cash_before"]))
        return self._source

    def reset(self, info: "MatchInfo") -> None:
        from bloonsim.trace.dataset import MIRROR_TYPES

        self._init_state()
        self.player = int(info.player)
        self._towers = frozenset(info.my_towers)
        self._powers = frozenset(info.my_powers)
        if self._peers is not None:
            self._peers[self.player] = self
        todo: list[_Item] = []
        k = 0
        src = [a for a in self._load() if int(a.player) == self.slot]
        rs = sorted((self._rec_starts or {}).items(), key=lambda x: x[1]) if self.retime else []
        rs_ticks = [x[1] for x in rs]
        amount = {id(ta): x for ta, x in self._wd or ()}
        rcash = {k: list(v) for k, v in (self._rec_cash or {}).items()}
        src += [ta for ta, _x in self._wd or ()]
        from bloonsim.trace.inputs import due_tick

        lag, rtt = self.send_lag, self.send_rtt

        def arrive(ta: "TimedAction") -> int:  # (k) a recorded send / cross-field power: lag or receiver's clock + rtt
            if ta.tick_recv is not None and int(ta.tick_recv) - int(ta.tick) <= -RECV_STALE_TICKS:
                return due_tick(dataclasses.replace(ta, tick_recv=None), lag, rtt)  # (k) [recv-stale]
            return due_tick(ta, lag, rtt)

        def due(ta: "TimedAction") -> int:
            # (k) [send-split] a send is bought at the sender's click (its recorded tick) and reaches the receiver at
            # its arrival tick + 1 (SendBloons.transit_ticks); a cross-field power acts at its arrival tick
            # (never after its arrival: the two clients' clocks differ by up to 18 ticks, so a receiver's tick_recv + rtt
            # can fall before the sender's stamp; the purchase then happens at the arrival tick, as unsplit)
            if self.split_sends and _split(ta):
                if isinstance(ta.action, A.ActivatePower):
                    # a cross-field power at the sender's click always: its readiness is the sender's tracker on the
                    # sender's clock (DUDODGR Eco Choke: click 603, tick_recv 591 + rtt 7 = 598 < ready at 600); the
                    # message then arrives at the shifted tick + 1, or one tick after the click when that is later
                    return int(ta.tick)
                return min(int(ta.tick), arrive(ta))
            return arrive(ta)

        def _split(ta: "TimedAction") -> bool:
            # a send, or [send-split] a cross-field power (it carries tick_recv: the other client relayed it): its
            # readiness and use are checked at the sender's click, the message travels to the arrival tick
            a = ta.action
            return isinstance(a, A.SendBloons) or (isinstance(a, A.ActivatePower) and ta.tick_recv is not None)

        for ta in sorted(src, key=due):
            a = ta.action
            if id(ta) in amount:  # (j) an inferred withdrawal
                self._wd_amount[len(todo)] = amount[id(ta)]
                self.n_wd += 1
            if type(a).__name__ in MIRROR_TYPES or ta.tracker_only:
                continue
            if self.collect and isinstance(a, _COLLECT_TYPES):
                self.n_skipped += 1
                continue
            if self.split_sends and _split(ta):
                # the arrival the unsplit rule gave (bought / used and posted at the arrival tick, delivered one tick on)
                a = dataclasses.replace(a, transit_ticks=max(1, arrive(ta) + 1 - due(ta)))
            it = _Item(idx=len(todo), tick=due(ta), action=a)
            cb = rcash.get((int(ta.tick), type(a).__name__))
            if cb:
                it.cash = cb.pop(0)
                self.n_cash_keyed += 1
            if arrive(ta) != int(ta.tick):
                self.n_lagged += 1
            if rtt is not None and ta.tick_recv is not None:
                self.n_recv += 1
            if isinstance(a, A.PlaceTower):
                it.ordinal = k
                k += 1
            if rs_ticks:  # (l) [retime] its record round and offset (before round 1's start: not re-timed)
                j = bisect.bisect_right(rs_ticks, it.tick) - 1
                if j >= 0:
                    it.rnd, it.roff = int(rs[j][0]), int(it.tick) - int(rs_ticks[j])
            todo.append(it)
        self._n_actions = len(todo)
        if self._rec_collects:
            # (n) [collects] each listed pickup as (dropping tower's placement ordinal, round, index in that round)
            for t0, keys in self._rec_collects:
                it = _Item(idx=-1, tick=int(t0), action=tuple(keys))
                if rs_ticks:
                    j = bisect.bisect_right(rs_ticks, it.tick) - 1
                    if j >= 0:
                        it.rnd, it.roff = int(rs[j][0]), int(it.tick) - int(rs_ticks[j])
                self._cq.append(it)
            self.n_col_ids = sum(len(k) for _t, k in self._rec_collects)
        if self.ace_phase:
            held = self._group_bursts(todo)
            todo = [it for it in todo if it.idx not in held]
        self._todo = todo

    # ------------------------------------------------------------------------------------------------ retime
    def _observe_round(self, obs: "Observation") -> None:
        """(l) [retime] The tick the simulator's round r started: the first observation showing round r (rounds
        skipped between two observations get that tick too). Called at the top of every ``act`` (idempotent)."""
        if not self.retime:
            return
        rn = int(obs.round or 0)
        t = int(obs.tick)
        while self._rmax < rn:
            self._rmax += 1
            self._rstart[self._rmax] = t
            rec = (self._rec_starts or {}).get(self._rmax)
            if rec is not None:
                self._shift_last = t - int(rec)

    def _proj(self, tick: int, rnd: int | None, roff: int) -> int:
        """(l) The re-timed due tick of a recorded input (record due tick ``tick``, record round ``rnd``, offset
        ``roff``): the simulator's start of ``rnd`` + ``roff``; a round not started yet: projected with the latest known
        (sim - record) round start difference. ``rnd`` None: ``tick``."""
        if rnd is None:
            return int(tick)
        s = self._rstart.get(rnd)
        return int(s) + int(roff) if s is not None else int(tick) + self._shift_last

    def _rt(self, it: _Item) -> int:
        """(l) The item's due tick on the simulator's clock (projected while its round has not started)."""
        return self._proj(it.tick, it.rnd, it.roff)

    def _due_of(self, it: _Item) -> int | None:
        """(l) The item's due tick on the simulator's clock; None while its record round has not started here."""
        if it.rnd is None:
            return int(it.tick)
        s = self._rstart.get(it.rnd)
        return None if s is None else int(s) + int(it.roff)

    def _ready(self, it: _Item, t: int) -> bool:
        d = self._due_of(it)
        return d is not None and d <= t

    def _take_due(self, it: _Item) -> None:
        """(l) An input leaving the recorded queue because it is due: its tick becomes its re-timed due tick, never
        before the previous input handed over (order)."""
        if not self.retime:
            return
        if it.rnd is not None:
            d = max(self._rt(it), self._last_due)
            sh = d - int(it.tick)
            self._shifts.append(sh)
            if sh:
                self.n_retimed += 1
            it.tick, it.rnd = d, None
        self._last_due = max(self._last_due, int(it.tick))

    def _group_bursts(self, todo: list[_Item]) -> set[int]:
        """(i) the re-path bursts and series of each tower; returns the input indices of the bursts after each series'
        head (held out of the recorded-tick queue, released by :meth:`_phase`)."""
        per: dict[int, list[_Item]] = {}
        for it in todo:
            a = it.action
            k = _ref_of(a)
            if k is not None and isinstance(a, A.TowerCommand) and a.command == "flight_path":
                per.setdefault(k, []).append(it)
        held: set[int] = set()
        for k, items in per.items():
            groups: list[list[_Item]] = []
            for it in items:
                if groups and it.tick - groups[-1][-1].tick <= ACE_BURST_GAP_TICKS:
                    groups[-1].append(it)
                else:
                    groups.append([it])
            prev: _Burst | None = None
            for g in groups:
                if prev is None or g[0].tick - prev.items[-1].tick > ACE_SERIES_GAP_TICKS:
                    b = _Burst(k=k, items=g, tick=g[0].tick, series=_Series(), fired=g[0].tick)
                else:
                    b = _Burst(k=k, items=g, tick=g[0].tick, series=prev.series, prev=prev)
                    held.update(it.idx for it in g)
                self._bursts.append(b)
                prev = b
        self._bursts.sort(key=lambda b: b.items[0].idx)
        return held

    def _plane(self, obs: "Observation", k: int) -> tuple[float, float] | None:
        """(i) the plane of the tower with placement ordinal k, relative to that tower: the own aircraft with the
        lowest id above the tower's (``engine.subtowers.spawn_aircraft`` creates it right after its tower), within
        three loop radii of the tower; None when the tower or the plane is not in sight."""
        sim = self._placed.get(k)
        if sim is None or k in self._sold:
            return None
        tw = None
        best = None
        for tv in obs.my_board.towers or ():
            if tv.id == sim and tv.kind == "tower":
                tw = tv
            elif tv.kind == "aircraft" and tv.id > sim and (best is None or tv.id < best.id):
                best = tv
        if tw is None or best is None:
            return None
        rel = (float(best.x) - float(tw.x), float(best.y) - float(tw.y))
        return rel if math.hypot(*rel) <= 400.0 else None

    def _release(self, b: _Burst, t: int, at: tuple[float, float] | None, locked: bool) -> None:
        shift = t - self._rt(b.items[0])  # (l) from its re-timed tick (the recorded one without re-timing)
        b.fired, b.locked, b.at = t, locked, at
        for it in b.items:
            it.tick, it.rnd = self._rt(it) + shift, None
        self._sched.extend(b.items)
        self._sched.sort(key=lambda x: (x.tick, x.idx))
        if locked:
            self.n_phase_locked += 1
        else:
            self.n_phase_fallback += 1

    def _phase(self, obs: "Observation", t: int) -> None:
        """(i) the series references at their heads' recorded ticks, then the held bursts that reach their phase."""
        planes: dict[int, tuple[tuple[float, float], tuple[float, float] | None]] = {}
        for k in {b.k for b in self._bursts if b.prev is None and b.series.ref_pos is None or b.fired is None}:
            rel = self._plane(obs, k)
            if rel is None:
                self._air_prev.pop(k, None)
                continue
            pv = self._air_prev.get(k)
            vel = None
            if pv is not None and pv[0] < t:
                n = float(t - pv[0])
                vel = ((rel[0] - pv[1]) / n, (rel[1] - pv[2]) / n)
            self._air_prev[k] = (t, rel[0], rel[1])
            planes[k] = (rel, vel)

        def take_ref(b: _Burst) -> None:
            p = planes.get(b.k)
            if p is None or p[1] is None:
                return
            sp = math.hypot(*p[1])
            if sp > 1e-6:
                b.series.ref_pos = p[0]
                b.series.ref_dir = (p[1][0] / sp, p[1][1] / sp)

        for b in self._bursts:
            # (l) [retime] a burst's tick is its first press's re-timed due tick (None: its round has not started)
            bt = self._due_of(b.items[0])
            if b.prev is None:  # a series head: its presses keep their recorded (re-timed) ticks
                if b.series.ref_pos is None and bt is not None and t >= bt and b.at is None:
                    take_ref(b)
                    b.at = planes[b.k][0] if b.k in planes else (math.nan, math.nan)
                continue
            if b.fired is not None or b.prev.fired is None or bt is None:
                continue
            pf = self._rt(b.prev.items[0]) if b.prev.prev is None else b.prev.fired  # a head fires at its tick
            earliest = max(bt - ACE_PHASE_WINDOW_TICKS, pf + (b.tick - b.prev.tick) // 2)
            if t < earliest:
                continue
            ser = b.series
            p = planes.get(b.k)
            if ser.ref_pos is None or ser.ref_dir is None or p is None or p[1] is None:
                if t >= bt:
                    if ser.ref_pos is None:
                        take_ref(b)  # no reference yet: this burst, at its recorded tick, is the reference
                    self._release(b, t, p[0] if p is not None else None, False)
                continue
            (rx, ry), (vx, vy) = p
            sp = math.hypot(vx, vy)
            dx, dy = ser.ref_pos[0] - rx, ser.ref_pos[1] - ry
            ux, uy = ser.ref_dir
            if (sp > 1e-6 and math.hypot(dx, dy) <= ACE_LOCK_PX and (vx * ux + vy * uy) / sp >= ACE_LOCK_COS
                    and -1.5 * sp <= (dx * vx + dy * vy) / sp <= 0.5 * sp):
                self._release(b, t, (rx, ry), True)
            elif t >= bt + ACE_PHASE_WINDOW_TICKS:
                self._release(b, t, (rx, ry), False)

    # ------------------------------------------------------------------------------------------------ results
    def _match(self, r: Any) -> _Sent | None:
        for i, s in enumerate(self._sent):
            if s.action == r.action:
                return self._sent.pop(i)
        for i, s in enumerate(self._sent):  # results carry the action as applied: fall back to its type, in order
            if type(s.action) is type(r.action):
                return self._sent.pop(i)
        return None

    def _board_id(self, obs: "Observation", a: A.PlaceTower) -> int | None:
        known = {v for v in self._placed.values() if v is not None}
        best, dist = None, 1.0
        for t in obs.my_board.towers or ():
            if t.kind != "tower" or t.type_name != a.tower or t.id in known:
                continue
            d = math.hypot(float(t.x) - float(a.x), float(t.y) - float(a.y))
            if d <= dist:
                best, dist = int(t.id), d
        return best

    def _reopen(self, it: _Item) -> None:
        if it.rnd is not None:  # (l) a path that did not settle its tick: its re-timed (projected) due tick
            it.tick, it.rnd = self._rt(it), None
        self._open.append(it)
        self._open.sort(key=lambda x: x.idx)

    def _set_cash(self, v: float) -> None:
        """(o) [record-cash] The seat's cash in the bound match's state = ``v`` (the C++ copy rebuilt)."""
        r = self._cash_r
        p = r.state.players[self.player]
        if abs(float(p.cash) - v) > 1e-3:
            self.n_cash_set += 1
            self.cash_set_abs += abs(float(p.cash) - v)
            p.cash = v
            r.invalidate()

    def _set_banks(self, t: int) -> None:
        """(o) [record-cash] Each standing bank of the seat, bound to its placement ordinal, holds the record's
        balance of that bank at engine tick ``t`` (``Ledger.bank_balance``: the midpoint of its interval, after the
        inferred withdrawals). Counter ``bank_set`` (times a balance was changed), ``bank_set_abs``."""
        from bloonsim.replay.ledger import Ledger

        if self._bank_rec is None or self.gd is None:
            return
        rec, off = self._bank_rec
        if self._ledger is None:
            self._ledger = Ledger(rec, self.gd)
        _lo, _hi, per = self._ledger.bank_balance(self.slot, int(t) + off)
        r = self._cash_r
        towers = r.state.sides[self.player].towers
        changed = False
        for k, (lo, hi) in per.items():
            tw = towers.get(self._placed.get(k)) if self._placed.get(k) is not None else None
            bank = getattr(tw, "bank", None)
            v = (float(lo) + float(hi)) / 2.0
            if bank is not None and abs(float(bank.balance) - v) > 1e-3:
                self.n_bank_set += 1
                self.bank_set_abs += abs(float(bank.balance) - v)
                bank.balance, changed = v, True
        if changed:
            r.invalidate()

    def _drop(self, it: _Item, why: str) -> None:
        self.dropped_by[why] += 1
        self._miss(it, f"dropped:{why}")
        if it.ordinal is not None:
            self._placed[it.ordinal] = None

    def _miss(self, it: _Item, why: str) -> None:
        """[base-replay] A recorded tower input (place / upgrade / sell) that will never be played: (tick, input type,
        why) in :attr:`core_misses` (``trace.propos.replay_base``'s ``rejected``: the boards differ from then on)."""
        name = type(it.action).__name__
        if name in ("PlaceTower", "UpgradeTower", "SellTower"):
            self.core_misses.append((int(self._tnow), name, str(why)))

    def _ingest(self, obs: "Observation") -> None:
        for r in obs.action_results:
            if int(r.player) != self.player:
                continue
            s = self._match(r)
            if s is None:  # a banana click, or a result of an action that is not ours
                continue
            it = s.item
            if r.accepted:
                self.n_accepted += 1
                if it.waited:
                    self.n_deferred_done += 1
                if it.ordinal is not None:
                    tid = (r.info or {}).get("tower_id")
                    if tid is None:
                        tid = self._board_id(obs, s.action)
                    self._placed[it.ordinal] = int(tid) if tid is not None else None
                if isinstance(s.action, A.SellTower) and _ref_of(it.action) is not None:
                    self._sold.add(int(_ref_of(it.action)))  # type: ignore[arg-type]
                if it.idx in self._wd_amount:
                    from bloonsim.trace.withdrawals import TOL_ABS

                    self.n_wd_done += 1
                    if float((r.info or {}).get("cash", 0.0) or 0.0) < self._wd_amount[it.idx] - TOL_ABS:
                        self.n_wd_short += 1
                continue
            reason = r.reason.value if r.reason is not None else "unknown"
            if (reason == "queue_full" and isinstance(s.action, A.SendBloons) and it.first_submit is not None
                    and int(obs.tick) <= it.first_submit + self.queue_retry_ticks):
                self.n_retried += 1
                self._reopen(it)
                continue
            if (reason in _POWER_RETRY_REASONS and isinstance(s.action, A.ActivatePower)
                    and getattr(s.action, "transit_ticks", None) is not None and it.first_submit is not None
                    and int(obs.tick) <= it.first_submit + self.power_retry_ticks):
                self.n_retried += 1  # [power-stamp] a cross-field power stamped up to a tick early: next tick
                self._reopen(it)
                continue
            if reason in _RETRY_REASONS:
                if int(obs.tick) - it.tick <= self.max_defer_ticks:
                    if not it.waited:
                        it.waited = True
                        self.n_deferred += 1
                    self._reopen(it)
                else:
                    self._drop(it, "cash" if reason == "insufficient_cash" else "locked")
                continue
            self.refused_by[f"{reason}:{input_kind(s.action)}"] += 1
            self._miss(it, reason)
            if it.ordinal is not None:
                self._placed[it.ordinal] = None

    # ------------------------------------------------------------------------------------------------ prices
    def _price(self, base: float, rnd: int) -> float:
        gd = self.gd
        p = float(base) * float(gd.rules.price_modifier)
        rpm = float(getattr(gd.rules, "round_price_modifier", 0.0) or 0.0)
        if rpm:
            n = max(int(rnd), 1) - 1
            if getattr(gd.rules, "compound_round_price", False):
                p *= (1.0 + rpm) ** n
            else:
                p += n * rpm * p
        return float(int(math.floor(p / 5.0 + 0.5)) * 5)

    def _resolve(self, a: Any) -> tuple[Any, str | None]:
        """(the action with its ordinal refs replaced, None) or (None, "wait" | "dead" | "sold")."""
        changes: dict[str, Any] = {}
        for f in ("tower_id", "target_tower_id"):
            tid = getattr(a, f, None)
            ko = ref_opp_ordinal(tid)
            if ko is not None:  # (m) [opp-ref] the opponent's ko-th placement (Knock Out)
                opp = (self._peers or {}).get(1 - self.player)
                if opp is None or ko in opp._sold or opp._placed.get(ko, 0) is None:
                    return None, "no_target"  # a bot opponent, or his tower was refused / dropped / sold
                if ko not in opp._placed:
                    return None, "wait"
                changes[f] = int(opp._placed[ko])
                continue
            raw = _sub_of(tid)
            if raw is not None:
                if raw in self._sub_bind and self._sub_bind[raw] not in self._subs_alive:
                    return None, "sub_gone"
                sim = self._bind_sub(raw)
                if sim is None:
                    return None, "wait_sub"
                changes[f] = sim
                continue
            if isinstance(tid, int) and not isinstance(tid, bool) and tid < 0:
                k = -tid - 1
                if k in self._sold:
                    return None, "sold"
                if k not in self._placed:
                    return None, "wait"
                real = self._placed[k]
                if real is None:
                    return None, "dead"
                changes[f] = real
        if isinstance(a, A.UpgradeTower) and a.rng_state is not None:  # a mirror's RNG copy, never an input
            changes["rng_state"] = None
        return (dataclasses.replace(a, **changes) if changes else a), None

    def _bind_sub(self, raw: int) -> int | None:
        """[sub-ids] the own sub-tower (an Engineer sentry) the recorded sub-tower id ``raw`` names. The recording
        gives neither its parent nor its creation ordinal, only the id order (a counter: creation order), so the
        binding keeps that order: ``raw`` binds to a standing own sub-tower not bound yet, created after the one bound
        to the next lower recorded id and before the one bound to the next higher id; of those the newest (a pro
        retargets a sentry right after it spawns). None while there is none (the input waits).

        [sub-ahead] The record's later inputs name sub-towers too: a recorded id between ``raw`` and the next higher
        bound one is a sentry created between them (standing now while it lives), so that many of the window's newest
        candidates are left to those ids: DUDOABA seat 0 retargets 11089 (7476), 11085 (7543), then 11087 (7718);
        11085 took the newest of 2304 / 2530 / 2800 / 3104 and 11087 found none between 3104 and 11089's 3349 (its
        three presses dropped at the cap). A higher id with no bound id above it may not be created yet: no reserve."""
        if raw in self._sub_bind:
            return self._sub_bind[raw]
        lo_r = max((r for r in self._sub_bind if r < raw), default=None)
        hi_r = min((r for r in self._sub_bind if r > raw), default=None)
        lo = -1 if lo_r is None else self._sub_bind[lo_r]
        hi = _NEVER if hi_r is None else self._sub_bind[hi_r]
        used = set(self._sub_bind.values())
        cands = sorted(s for s in self._subs_alive if lo < s < hi and s not in used)
        if not cands:
            return None
        n_hi = 0 if hi_r is None else sum(1 for r in self._sub_raws() if raw < r < hi_r and r not in self._sub_bind)
        self._sub_bind[raw] = cands[max(0, len(cands) - 1 - n_hi)]
        return self._sub_bind[raw]

    def _sub_raws(self) -> list[int]:
        """[sub-ahead] every recorded sub-tower id of the seat's inputs, ascending (memoized)."""
        if self._sub_raw_ids is None:
            ids: set[int] = set()
            for ta in self._source or ():
                for f in ("tower_id", "target_tower_id"):
                    r = _sub_of(getattr(ta.action, f, None))
                    if r is not None:
                        ids.add(int(r))
            self._sub_raw_ids = sorted(ids)
        return self._sub_raw_ids

    def _cost(self, obs: "Observation", a: Any) -> tuple[float, str | None]:
        """(estimated price, None) or (0, a wait reason)."""
        gd = self.gd
        if isinstance(a, A.SendBloons):
            opt = next((o for o in obs.send_menu if o.bloonset == a.bloonset), None)
            if opt is None:
                return 0.0, None
            if not opt.unlocked:
                return 0.0, "locked"
            c = float(opt.cost)
            if a.camo and opt.camo_cost is not None:
                c += float(opt.camo_cost) - float(opt.cost)
            if a.regrow and opt.regrow_cost is not None:
                c += float(opt.regrow_cost) - float(opt.cost)
            return c, None
        if gd is None:
            return 0.0, None
        if isinstance(a, A.PlaceTower):
            td = gd.towers.get(a.tower)
            return (self._price(float(td.base_cost), obs.round) if td is not None else 0.0), None
        if isinstance(a, A.UpgradeTower):
            tv = next((t for t in obs.my_board.towers or () if t.id == a.tower_id), None)
            td = gd.towers.get(tv.type_name) if tv is not None else None
            if td is None:
                return 0.0, None
            prices = td.upgrade_prices[a.path] if 0 <= a.path < len(td.upgrade_prices) else ()
            tier = (tv.p1, tv.p2)[a.path] + sum(1 for s in self._sent if isinstance(s.action, A.UpgradeTower)
                                                and s.action.tower_id == a.tower_id and s.action.path == a.path)
            return (self._price(float(prices[tier]), obs.round) if tier < len(prices) else 0.0), None
        return 0.0, None

    # ------------------------------------------------------------------------------------------------ act
    def act(self, obs: "Observation") -> Sequence[Any]:
        if obs.match_over:
            return ()
        self._tnow = int(obs.tick)
        self._observe_round(obs)
        self._ingest(obs)
        t = int(obs.tick)
        if self._bursts:
            self._phase(obs, t)
            while self._sched and self._sched[0].tick <= t:
                self._reopen(self._sched.pop(0))
        while self._qi < len(self._todo) and self._ready(self._todo[self._qi], t):
            it = self._todo[self._qi]
            self._take_due(it)
            self._reopen(it)
            self._qi += 1
        out: list[Any] = []
        self._subs_alive = frozenset(int(tv.id) for tv in obs.my_board.towers or () if tv.kind == "subtower")
        cash = float(obs.me.cash or 0.0) - sum(s.cost for s in self._sent)
        keep: list[_Item] = []
        # (f) ordinal -> the lowest input index of an upgrade of that tower still waiting or without a result
        upgrading: dict[int, int] = {}
        for s in self._sent:
            k = _ref_of(s.item.action)
            if k is not None and isinstance(s.action, A.UpgradeTower):
                upgrading[k] = min(upgrading.get(k, _NEVER), s.item.idx)
        # (f) the same without the upgrades only waiting for cash: what a bank withdrawal waits behind (it is the
        # cash the upgrade waits for)
        upg_held = dict(upgrading)
        banks = {int(tv.id) for tv in obs.my_board.towers or () if _is_bank(tv)}
        for it in self._open:
            a = it.action
            if isinstance(a, A.ActivatePower) and a.power not in self._powers:
                self._drop(it, "power")
                continue
            act, why = self._resolve(a)
            if why in ("dead", "sold", "sub_gone", "no_target"):
                self._drop(it, {"dead": "ref", "sold": "sold", "sub_gone": "subtower",
                                "no_target": "power_no_target"}[why])
                continue
            k = _ref_of(a)
            if isinstance(a, A.UpgradeTower) and k is not None and t - it.tick <= self.max_defer_ticks:
                upgrading[k] = min(upgrading.get(k, _NEVER), it.idx)  # kept or submitted below
            cost = 0.0
            if act is not None:
                cost, why = self._cost(obs, act)
                if why is None and it.cash is not None and self._cash_r is not None:
                    # (o) [record-cash] the record's cash before this purchase, at least its price (the record bought
                    # it; its cash_before is a model of a <= 2 s old sample), the submissions still in flight added
                    c = max(float(it.cash), cost)
                    self._set_cash(c + sum(s.cost for s in self._sent))
                    self._set_banks(t)
                    cash, it.cash = c, None
                if why is None and cost > cash + 1e-6:
                    why = "cash"
            if (isinstance(a, A.UpgradeTower) and k is not None and why != "cash"
                    and t - it.tick <= self.max_defer_ticks):
                upg_held[k] = min(upg_held.get(k, _NEVER), it.idx)  # submitted below, or held for another reason
            before = upgrading
            if isinstance(a, A.WithdrawBank) and k is not None:
                if self._placed.get(k) in banks:
                    before = upg_held
                elif why is None and upgrading.get(k, _NEVER) < it.idx <= upg_held.get(k, _NEVER):
                    self._wd_not_bank.add(it.idx)  # not a bank yet: the old rule holds it
            if why is None and k is not None and before.get(k, _NEVER) < it.idx and _after_upgrade(a):
                why = "order"
            if why is not None:
                if t - it.tick > self.max_defer_ticks:
                    self._drop(it, {"wait": "ref", "wait_sub": "subtower"}.get(why, why))
                    continue
                if not it.waited:
                    it.waited = True
                    self.n_deferred += 1
                keep.append(it)
                continue
            if isinstance(a, A.SellTower) and k is not None:
                # (g) the sale supersedes the earlier inputs on that tower still waiting (the recorded upgrade
                # before the sale is one the player could not afford here): dropped, not refused as no_such_tower
                kept = []
                for o in keep:
                    if _ref_of(o.action) == k:
                        self._drop(o, "sold")
                    else:
                        kept.append(o)
                keep = kept
            cash -= cost
            out.append(act)
            self._sent.append(_Sent(it, act, cost))
            if it.first_submit is None:
                it.first_submit = t
            self.n_submitted += 1
        self._open = keep
        if self._rec_collects:
            out.extend(self._replay_collects(obs, t))  # (n) the record's pickups; no clicks of its own
        elif self.collect:
            out.extend(self._bananas(obs))
        return tuple(out)

    def _replay_collects(self, obs: "Observation", t: int) -> list[Any]:
        """(n) [collects] The recorded collect events due now. A listed pickup is (dropping tower's placement ordinal,
        round, index); here it is the index-th pickup the slot's tower of that ordinal dropped in that round (own
        pickups in spawn order: id order within a tick). It is collected (``CollectIds``); one not dropped yet is
        collected in the tick it appears (``collects_late``), and given up two rounds on (``collects_never_spawned``);
        one already gone (``collects_expired``) or whose tower is not standing here (``collects_no_tower``) is a
        contradiction."""
        cols = obs.my_board.collectables or ()
        alive = {int(c.id) for c in cols}
        for i in self._alive_prev - alive:
            self._gone[i] = t
        self._alive_prev = alive
        rnd = int(obs.round or 0)
        placed = {int(v) for v in self._placed.values() if v is not None}
        for c in sorted((c for c in cols if int(c.id) not in self._seen_ids), key=lambda c: int(c.id)):
            self._seen_ids.add(int(c.id))
            self._spawn_tick[int(c.id)] = t
            key = (int(getattr(c, "owner_tower", 0) or 0), rnd)
            n = self._drops.get(key, 0)
            self._drops[key] = n + 1
            self._spawned[(key[0], rnd, n)] = int(c.id)
            if key[0] not in placed:
                self._orphans.setdefault(rnd, []).append(int(c.id))
        while self._cqi < len(self._cq) and self._ready(self._cq[self._cqi], t):
            it = self._cq[self._cqi]
            self._cqi += 1
            self.n_col_events += 1
            self._want.extend((k, t) for k in it.action)
        keep: list[tuple[Any, int]] = []
        ids: list[int] = []
        for k, t0 in self._want:
            ordn, r, i = k
            if ordn is None:
                # a pickup no placed tower of the record dropped (an ability's, e.g. a Buccaneer's 1750 crate): the
                # next unclaimed such pickup of that round here, in spawn order
                sid = next((x for x in self._orphans.get(int(r), ()) if x not in self._orphan_used), None)
                if sid is None:
                    if rnd > int(r) + 1:
                        self.n_col_no_tower += 1
                    else:
                        keep.append((k, t0))
                    continue
                self._orphan_used.add(sid)
                if sid in alive:
                    ids.append(sid)
                    self.n_col_done += 1
                    self.n_col_orphan += 1
                    if t > t0:
                        self.n_col_late += 1
                elif t - self._gone.get(sid, -_NEVER) <= COLLECT_MATCH_TICKS:
                    self.n_col_before += 1
                else:
                    self.n_col_expired += 1
                continue
            tw = self._placed.get(int(ordn))
            if tw is None:
                if ordn is not None and int(ordn) not in self._placed:
                    keep.append((k, t0))  # its tower is not placed yet here
                else:
                    self.n_col_no_tower += 1
                continue
            sid = self._spawned.get((int(tw), int(r), int(i)))
            if sid is None:
                if rnd > int(r) + 1:
                    self.n_col_never += 1
                else:
                    keep.append((k, t0))
                continue
            if sid in alive:
                ids.append(sid)
                self.n_col_done += 1
                if t > t0:
                    self.n_col_late += 1
                    self._log_collect("late", t, t0, k, sid, tw)
            elif t - self._gone.get(sid, -_NEVER) <= COLLECT_MATCH_TICKS:
                # gone just before: taken here by the slot's own collector (a Monkey Farmer); event 31 reports every
                # pickup of the client, the farmer's too, so this is the same pickup taken within the clocks' offset
                self.n_col_before += 1
            else:
                self.n_col_expired += 1
                self._log_collect("expired", t, t0, k, sid, tw)
        self._want = keep
        return [A.CollectIds(tuple(ids))] if ids else []

    def _log_collect(self, kind: str, t: int, t0: int, k: Any, sid: int, tw: Any) -> None:
        """[collects-log] One readable contradiction entry (the first :data:`COLLECT_LOG_CAP` of each kind)."""
        n = self._col_log_n.get(kind, 0)
        if n >= COLLECT_LOG_CAP:
            return
        self._col_log_n[kind] = n + 1
        ordn, r, i = k
        self._col_log.append({"kind": kind, "tick": int(t), "due": int(t0), "ordinal": ordn, "round": int(r),
                              "index": int(i), "pickup": int(sid), "tower": int(tw),
                              "spawned": self._spawn_tick.get(int(sid)), "gone": self._gone.get(int(sid))})

    def _bananas(self, obs: "Observation") -> list[A.CollectAt]:
        """Clicks on the player's own pickups once they settled (or are about to expire)."""
        cols = obs.my_board.collectables or ()
        seen: dict[int, tuple[float, float]] = {}
        clicks: list[A.CollectAt] = []
        t = int(obs.tick)
        for c in sorted(cols, key=lambda c: (c.expires_in, c.id)):
            seen[c.id] = (c.x, c.y)
            p = self._collect_prev.get(c.id)
            settled = p is not None and math.hypot(c.x - p[0], c.y - p[1]) <= _SETTLE_PX
            if not (settled or c.expires_in <= _EXPIRY_MARGIN_S):
                continue
            last = self._clicked.get(c.id)
            if last is not None and t - last < _RECLICK_TICKS:
                continue
            self._clicked[c.id] = t
            clicks.append(A.CollectAt(float(c.x), float(c.y)))
        self._collect_prev = seen
        self._clicked = {cid: v for cid, v in self._clicked.items() if cid in seen}
        return clicks

    # ------------------------------------------------------------------------------------------------ report
    def stats(self) -> dict[str, Any]:
        unplayed = (len(self._todo) - self._qi) + len(self._open) + len(self._sched) + sum(
            len(b.items) for b in self._bursts if b.fired is None)
        by_reason: Counter[str] = Counter()
        for key, n in self.refused_by.items():
            by_reason[key.split(":", 1)[0]] += n
        wd = ({"withdrawals_inferred": self.n_wd, "withdrawals_done": self.n_wd_done,
               "withdrawals_short": self.n_wd_short, "withdrawals_not_bank": len(self._wd_not_bank)}
              if self.n_wd else {})
        if self.send_lag or self.send_rtt is not None:
            wd = {**wd, "send_lag": self.send_lag, "send_rtt": self.send_rtt, "sends_lagged": self.n_lagged,
                  "sends_recv": self.n_recv}
        if self._rec_collects:
            # (n) [collects] events / ids of the record, ids collected (late: after the event, at their spawn), ids
            # whose mapped pickup was gone (expired / collected) or never spawned: the mapping's contradictions
            wd = {**wd, "collect_events": self.n_col_events, "collect_ids": self.n_col_ids,
                  "collects_done": self.n_col_done, "collects_late": self.n_col_late,
                  "collects_taken_before": self.n_col_before,
                  "collects_expired": self.n_col_expired, "collects_never_spawned": self.n_col_never,
                  "collects_no_tower": self.n_col_no_tower, "collects_orphan": self.n_col_orphan,
                  "collects_waiting": len(self._want),
                  "pickups_spawned": len(self._spawned), "collect_contradictions": list(self._col_log)}
        if self._cash_r is not None:
            # (o) [record-cash] purchases keyed to a recorded cash_before; times the cash was set, and the summed
            # absolute correction
            wd = {**wd, "cash_keyed": self.n_cash_keyed, "cash_set": self.n_cash_set,
                  "cash_set_abs": round(self.cash_set_abs, 1), "bank_set": self.n_bank_set,
                  "bank_set_abs": round(self.bank_set_abs, 1)}
        if self.retime:
            sh = sorted(self._shifts)
            wd = {**wd, "retime": True, "retimed": self.n_retimed,
                  "retime_shift_p50": sh[len(sh) // 2] if sh else None,
                  "retime_shift_max": max(sh, key=abs) if sh else None,
                  "rounds_seen": self._rmax, "round_starts_known": len(self._rec_starts or {})}
        return {"actions": self._n_actions, "submitted": self.n_submitted, "accepted": self.n_accepted,
                "deferred": self.n_deferred, "deferred_done": self.n_deferred_done,
                "dropped": sum(self.dropped_by.values()), "dropped_by": dict(sorted(self.dropped_by.items())),
                "refused": sum(self.refused_by.values()), "refused_by": dict(sorted(by_reason.items())),
                "refused_by_kind": dict(sorted(self.refused_by.items())),
                "retried": self.n_retried, "skipped": self.n_skipped, "unplayed": unplayed,
                "phase_locked": self.n_phase_locked, "phase_fallback": self.n_phase_fallback, **wd}

    def eval_report(self) -> dict[str, Any]:
        return {"pro": {"match_id": self.match_id, "slot": self.slot, "name": self.player_name, "rank": self.rank,
                        "side": self.side, **self.stats()}}


# ----------------------------------------------------------------------------------------------------------------
# the dataset's pro slots (the harness's candidate pool)
# ----------------------------------------------------------------------------------------------------------------

_POOL: dict[str, tuple[Any, dict[str, dict[str, Any]]]] = {}


def record_slot(rec: dict[str, Any], slot: int) -> dict[str, Any]:
    """One slot of a dataset record as a candidate row: ``match_id``, ``slot``, ``map``, ``side`` (the recorded map
    side), ``towers`` (the record's loadout without its lottery tower, in record order, at most 3), ``name``,
    ``rank``, ``mode`` / ``ruleset`` / ``powers`` (the fields ``trace.propos.record_config`` reads)."""
    from bloonsim.trace import dataset_tables as DT

    pl = DT._player(rec, slot)
    sides = list(rec.get("sides") or ("left", "right"))
    lottery = DT.loadout_of(rec, slot)[1]
    towers = [t for t in (pl.get("towers") or []) if t != lottery][:3]
    return {"match_id": str(rec["match_id"]), "slot": int(slot), "map": str(rec.get("map")),
            "side": str(pl.get("side") or sides[slot]), "towers": tuple(towers), "name": pl.get("name"),
            "rank": pl.get("rank"),
            # the record's rules and powers as ``trace.propos.record_config`` reads them
            "mode": str(rec.get("mode") or "Arena"), "ruleset": str(rec.get("ruleset") or "Default"),
            "powers": tuple(pl.get("powers_sim") or pl.get("powers") or ())}


def record_round_starts(rec: dict[str, Any]) -> dict[int, int]:
    """(l) [retime] ``round -> engine tick`` of a record's round starts (``rec["rounds"][i]["start"][0]`` minus
    ``tick_offset``, as ``tools/probe_rounds.py`` reads them)."""
    off = int(rec.get("tick_offset") or 0)
    return {int(x["round"]): int(x["start"][0]) - off for x in rec.get("rounds") or ()
            if (x.get("start") or [None])[0] is not None}


def load_records(dataset: str | Path) -> dict[str, dict[str, Any]]:
    """``match_id -> record`` of a dataset's ``matches.jsonl`` (cached per path and file mtime)."""
    from bloonsim.trace import dataset as DS

    p = Path(dataset)
    f = p / DS.MATCHES
    key = str(p.resolve())
    stamp = f.stat().st_mtime_ns if f.is_file() else None
    hit = _POOL.get(key)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    recs = {str(r["match_id"]): r for r in DS.load_matches(p)}
    _POOL[key] = (stamp, recs)
    return recs


def pro_candidates(dataset: str | Path, map_name: str | None, gd: "GameData | None" = None) -> list[dict[str, Any]]:
    """The candidate slots on ``map_name`` (None: every map): every slot ``dataset_tables.pro_slots`` accepts (both
    slots of a pro-room match), of a record whose sends are attributed to their sender (``sends_attributed``: not
    Play With Fire), whose loadout's towers are all in the native tower set (the harness runs on the C++ pool) and in
    ``gd.towers``; sorted by (match_id, slot)."""
    from bloonsim.fast.bridge import native_tower_types
    from bloonsim.trace import dataset_tables as DT

    nat = native_tower_types()
    out = []
    for mid, rec in sorted(load_records(dataset).items()):
        if (map_name is not None and rec.get("map") != map_name) or not DT.sends_attributed(rec):
            continue
        for s in DT.pro_slots(rec):
            row = record_slot(rec, s)
            if not row["towers"]:
                continue
            if nat is not None and not all(t in nat for t in row["towers"]):
                continue
            if gd is not None and not all(t in gd.towers for t in row["towers"]):
                continue
            out.append(row)
    return out
