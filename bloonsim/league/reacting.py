"""The reacting pro seat (``docs/league/DESIGN_OPPONENT.md`` §2.1, §2.2, brief R-A).

:class:`ReactingProPlayer` is :class:`bloonsim.players.pro.ProReplayPlayer` (his recorded economy, build and sends,
unchanged) plus a defence that looks at his own field. Everything he buys comes from his own record while it lasts;
the model decides only when and how much.

* **Type** (:func:`seat_type`): the commonest ``fit.rule_label`` over the ``fit.rush_rows([rec])`` rows in which this
  seat defended; no rows or a tie: the room prior's most likely type (``defender_types.json`` ``priors[room]``).
* **Trigger**: (a) our sends on his field form a rush (``instant.RushDetector`` with the dataset's rule:
  ``dataset_tables.RUSH_GAP_TICKS``, ``RUSH_MIN_COST``, ``RUSH_INCOME_MULT``; the sender's income is read from the
  match), or (b) he loses a life while a wave of ours is on his field or queued to it. A trigger while a threat is on
  joins it.
* **Delay**: one draw per threat from the type's latency cell (round band x ``humanreact.threat_class``), seeded
  ``policy.stream(fixture seed, "league.react.<trigger tick>")`` (first draw the delay, second the spend fraction),
  clipped to the cell's :data:`DELAY_CLIP_Q` percentiles; ``strongest``: the cell's 10th percentile. A life lost to
  our wave while the reaction is pending redraws the delay from the same cell (clipped, seeded
  ``"league.react.leak.<tick>"``) counted from that tick, and the earlier reaction tick is kept.
* **Reading** (:func:`lives_lost_if`): a clone of the live match stepped with no new input until his field and
  incoming queue are clear (cap ``dataset_tables.RUSH_WINDOW_TICKS``). None lost: he buys nothing and the threat
  closes.
* **What he buys**: his remaining recorded defence purchases (non-eco placements at his recorded spots, upgrades of
  non-eco towers; withheld ones included) in recorded order, brought forward, up to the first one recorded more than
  :data:`BRING_FORWARD_TICKS` after now. A placement whose spot is held now by a tower his record sells later is left
  out with its upgrades (:data:`SKIP_SPOT_SOLD_LATER`; they stay for their recorded ticks). Camo / lead on his field
  that nothing he has or brings forward pops: the first recorded purchase that does (with its tower's earlier steps)
  goes first; without one, the cheapest loadout tower that does at 0-0 (at its ``policy.menu_for`` spot). No
  recorded defence purchase left at all: the type's menu (``policy.menu_for``: next tiers of the most invested
  towers, a new tower at the pro book spot).
* **How much**: budget = the spend-fraction draw (clipped to :data:`SPEND_CLIP_Q` percentiles; default unclipped) x
  (cash + the
  ``policy._sell_menu`` value in a burst that may sell); spendable = the budget when he may sell, else at most his
  cash. The affordable list is the longest prefix within it; he takes the shortest prefix that loses at most
  :data:`TOLERANCE_LIVES` more than the whole affordable prefix (binary search over prefixes, each read on a clone).
  With :data:`DEATH_ALL_IN` (off by default), a death reading (lives lost >= his lives): fraction 1, the whole
  affordable list, no search.
* **Free actions** (first burst; only with :data:`REACT_POWERS`, off by default, and for ``strongest``): Tower Boost
  when ``DefenderType.fires_boost(rush RBE)``, Red Hot Spikes, abilities and other defensive powers when the type
  uses them; his next recorded use of that power is brought forward, else a new use (``policy._power_menu``:
  ``instant.rhs_point`` for the spikes). Only a power with a use left and ready. Off: his recorded uses fire at their
  recorded ticks.
* **Sells**: only if the type sells, only in the first burst, only on a death reading
  (:data:`REACT_SELL_ONLY_ON_DEATH`), only as far as the chosen purchases need (farms first, never a tier-3 bank).
  ``strongest``: every burst.
* **Again**: while the threat is on, a new reading and burst every ``reburst_ticks`` from cash only (``strongest``:
  every 60 ticks while he leaks, budget all cash and sellable farms); the threat ends after ``reburst_ticks`` without
  a life lost, or when a reading finds nothing to lose.
* **Economy under threat**: his recorded farm placements and farm upgrades (:data:`ECO` towers) wait, in order,
  while a threat is on (:data:`FARM_GATE_LIMITED`, off by default: only between a threat's opening and its first
  burst, at most :data:`FARM_GATE_MAX_TICKS` past their recorded tick); a recorded farm purchase is never dropped for
  lack of cash (it waits until the cash is there).
* **Withhold** (``withhold=True``, the validity run): his own recorded defence purchases and defensive power uses
  inside a recorded rush window against him (``dataset_tables.rush_events``, first spawn to window end, engine ticks
  = record ticks - ``tick_offset``) do not fire unless due; they stay in his list for a burst to bring forward, and
  each fires by itself at its tick + min(the :data:`WITHHOLD_RELEASE_Q` latency of the type's cell for the covering
  rush's round band and ``family``, :data:`WITHHOLD_RELEASE_CAP` ticks; default 0: at its recorded tick) if no burst
  took it earlier. A seat whose type never reacts (``no_reaction``) is not withheld at all.
* **Parking**: a due recorded input that names a tower whose placement is not handed to the parent yet (withheld, or a
  farm waiting in the economy gate) is parked instead of waiting out the parent's defer cap and being dropped as
  ``ref``; parked inputs count in his list and are released in recorded order once every placement they name is
  resolved (placed, dropped or sold).

Sharing the parent's queue: a brought-forward recorded input gets ``tick = now`` and goes to the parent's open list;
it keeps its placement ordinal, so later recorded inputs on that tower resolve and it is bought once. A model-only
action (a sale, a menu purchase, a new power use) is a new item in the same list, so the parent's cash rule, result
matching and rule (g) apply to it. A tower the model sells is named by its ordinal ref, so the parent marks it sold
when the sale is accepted and drops later inputs on it.

Fallback (``DESIGN_OPPONENT.md`` §7.2): when the match is not bound or a clone fails, no reading is made and he
spends the whole affordable list at every trigger (``react.fallback`` says why). ``dry`` (a check, not a kind):
``"read"`` triggers and reads but never acts and holds nothing; ``"none"`` neither reads nor acts (the open-loop
parent), so the two give the same digest exactly when the readings leave the live match untouched.

Determinism: the only draws are the per-threat streams above; the clone readings are deterministic.
"""

from __future__ import annotations

import dataclasses
from collections import Counter
from dataclasses import dataclass
from typing import Any, NamedTuple, Sequence

from bloonsim.match import actions as A
from bloonsim.players.pro import ProReplayPlayer, _Item, _ref_of
from bloonsim.trace.inputs import OPP_REF_BASE

KINDS = ("pro_reacting", "pro_recorded", "pro_strongest")
#: a prefix may lose this many lives more than the whole affordable list (§2.1 "How much")
TOLERANCE_LIVES = 2
#: the reading steps the clone in chunks of this many ticks
READ_CHUNK_TICKS = 60
#: ``strongest``: a new reading this often while he leaks (§2.2)
STRONGEST_GAP_TICKS = 60
#: ``strongest``: the latency percentile (§2.2)
STRONGEST_LATENCY_Q = 0.10
#: every delay draw is clipped to these percentiles of its latency cell (coordinator 2026-11-13)
DELAY_CLIP_Q = (0.10, 0.90)
#: ``withhold``: a withheld recorded input fires at its recorded tick plus min(this percentile of the type's latency
#: cell for the recorded rush that covers it (round band, threat class), :data:`WITHHOLD_RELEASE_CAP` ticks), unless
#: a burst brought it forward earlier. Default cap 0: it fires at its recorded tick (coordinator 2026-11-13, the
#: reacting-dx analysis; the old rule was cap 600 with the 50th percentile)
WITHHOLD_RELEASE_Q = 0.5
WITHHOLD_RELEASE_CAP = 0
#: False: a burst neither brings a recorded power use forward nor makes a power use (or a tower ability use) the
#: record never made; recorded uses fire at their recorded ticks. True: the free actions of a first burst (module
#: docstring). ``strongest`` keeps its free actions either way (§2.2)
REACT_POWERS = False
#: True: a burst may sell only when the reading without the sale is death (lives lost >= his lives), and the sellable
#: value counts in the budget only in a burst that may sell. False: the old rule (the type sells, first burst; the
#: first burst's budget counts the sellable value either way)
REACT_SELL_ONLY_ON_DEATH = True
#: a burst brings forward only recorded purchases up to the first one recorded more than this many ticks after now
#: (None: no limit, the old rule); the type's menu is used only when the record has no defence purchase left at all
BRING_FORWARD_TICKS: int | None = 600
#: True: a recorded placement whose spot is held now by a tower his record sells later is not brought forward (nor its
#: upgrades: they stay for their recorded ticks). False: listed anyway (the old rule; the engine refuses it)
SKIP_SPOT_SOLD_LATER = True
#: True: a death reading (lives lost >= his lives) spends all his cash (and the sellable value when he may sell) on the
#: whole affordable list, with no spend fraction and no prefix search. False: the old rule. Off by default with
#: :data:`SPEND_CLIP_Q` (2026-11-13 sweep: on, death agreement fell 0.10 / 0.23 / 0.10 in bands 6-10 / 11-15 / 16-20)
DEATH_ALL_IN = False
#: the spend-fraction draw is clipped to these percentiles of the type's spend fraction (as :data:`DELAY_CLIP_Q` clips
#: the delay; the tried value (0.10, 0.90)); (0.0, 1.0): unclipped, the old rule and the default (with DEATH_ALL_IN)
SPEND_CLIP_Q = (0.0, 1.0)
#: True: the economy gate holds a farm input under a threat only between the threat's opening and its first burst, and
#: at most :data:`FARM_GATE_MAX_TICKS` past its recorded tick. False: the old rule (held while any threat is on), the
#: default until it is measured without :data:`DEATH_ALL_IN` (2026-11-13)
FARM_GATE_LIMITED = False
#: the longest a farm input is held under a threat past its recorded tick (None: the type's ``reburst_ticks``, else
#: :data:`DEFAULT_GAP_TICKS`)
FARM_GATE_MAX_TICKS: int | None = None
#: a type without a re-burst gap (the policy's fallback, ``opponent/policy.py``)
DEFAULT_GAP_TICKS = 180
#: the economy towers: their purchases are economy, never defence (``opponent/fit.py`` ``ECO``)
ECO = ("BananaFarm", "MonkeyBank", "MonkeyFarmer")
#: model-only items get input indices from here (after every recorded one)
_SYN_BASE = 1 << 40
TOWER_BOOST = "TowerPower_Boost"
RED_HOT_SPIKES = "TrackPower_RedHotSpikes"


class LocalRef(NamedTuple):
    """In :func:`lives_lost_if`'s ``actions``: a ``tower_id`` naming the tower placed by ``actions[index]``."""

    index: int


def _refs(a: Any) -> list[int]:
    """The placement ordinals an input names (``tower_id`` and ``target_tower_id`` ordinal refs ``-(k+1)``)."""
    out = []
    for f in ("tower_id", "target_tower_id"):
        tid = getattr(a, f, None)
        if isinstance(tid, int) and not isinstance(tid, bool) and OPP_REF_BASE < tid < 0:  # own placements only
            out.append(-tid - 1)
    return out


# ------------------------------------------------------------------------------------------------------------------
# the seat's type
# ------------------------------------------------------------------------------------------------------------------
def seat_type(rec: dict, slot: int, *, gd: Any = None, types: Sequence[Any] | None = None) -> tuple[Any, dict]:
    """(the ``DefenderType`` of seat ``slot`` of ``rec``, the evidence ``{labels, n, room, source}``): the commonest
    ``fit.rule_label`` over the ``fit.rush_rows([rec])`` rows whose rush (``dataset_tables.rush_events(rec)[idx]``) had
    this seat as defender (``source`` ``"seat"``); no rows or a tie: the room prior's most likely type (``source``
    ``"room_prior"`` / ``"room_prior_tie"``; room = ``fit.room_class(rec)``)."""
    from bloonsim.opponent import fit
    from bloonsim.opponent.types import load_types, room_prior
    from bloonsim.trace import dataset_tables as DT

    tys = tuple(types) if types is not None else load_types()
    by = {t.name: t for t in tys}
    evs = DT.rush_events(rec)
    rows = [r for r in fit.rush_rows([rec], gd=gd)
            if 0 <= int(r["idx"]) < len(evs) and int(evs[int(r["idx"])]["defender"]) == int(slot)]
    labels = Counter(fit.rule_label(r) for r in rows)
    room = fit.room_class(rec)
    top = labels.most_common()
    ev = {"labels": dict(sorted(labels.items())), "n": len(rows), "room": room}
    if top and (len(top) == 1 or top[0][1] > top[1][1]) and top[0][0] in by:
        return by[top[0][0]], {**ev, "source": "seat"}
    prior = room_prior(tys, room)
    name = sorted(prior, key=lambda n: (-prior[n], n))[0]
    return by[name], {**ev, "source": "room_prior_tie" if top else "room_prior"}


# ------------------------------------------------------------------------------------------------------------------
# the reading
# ------------------------------------------------------------------------------------------------------------------
def _field_clear(r: Any, slot: int) -> bool:
    return not r.sent_alive(slot) and r.queue_len(slot) == 0 and r.inflight_sends(1 - slot) == 0


def _local(a: Any) -> int | None:
    tid = getattr(a, "tower_id", None)
    return int(tid.index) if isinstance(tid, LocalRef) else None


def _submit_all(c: Any, slot: int, actions: Sequence[Any]) -> None:
    """Submit ``actions`` for ``slot`` on the clone ``c`` now; one naming a :class:`LocalRef` goes one tick later,
    with the id the engine gave that placement (dropped when the placement was refused)."""
    seqs: dict[int, int] = {}
    later: list[Any] = []
    for j, a in enumerate(actions):
        if _local(a) is not None:
            later.append(a)
            continue
        sa = c.submit(slot, a)
        if isinstance(a, A.PlaceTower):
            seqs[j] = int(sa.seq)
    if not later:
        return
    n0 = len(c.state.action_results)
    c.step(1)
    by_seq = {int(x.seq): x for x in c.state.action_results[n0:] if int(x.player) == slot}
    for a in later:
        x = by_seq.get(seqs.get(int(_local(a)), -1))  # type: ignore[arg-type]
        tid = (x.info or {}).get("tower_id") if x is not None and x.accepted else None
        if tid is None or c.over:
            continue
        c.submit(slot, dataclasses.replace(a, tower_id=int(tid)))


def lives_lost_if(rollout: Any, slot: int, actions: Sequence[Any] = (), cap_ticks: int | None = None) -> int:
    """The lives ``slot`` loses on a clone of ``rollout`` with ``actions`` submitted for him now (sim ids; a
    :class:`LocalRef` names a placement of the same list) and no other new input, stepped in
    :data:`READ_CHUNK_TICKS` chunks until his field and incoming queue are empty (cap ``RUSH_WINDOW_TICKS``). The
    live match is not touched."""
    from bloonsim.trace.dataset_tables import RUSH_WINDOW_TICKS

    cap = int(RUSH_WINDOW_TICKS if cap_ticks is None else cap_ticks)
    slot = int(slot)
    c = rollout.clone()
    before = max(0, int(c.lives(slot)))
    if actions:
        _submit_all(c, slot, actions)
    end = int(c.tick) + cap
    while not c.over and c.tick < end:
        ran = c.step(min(READ_CHUNK_TICKS, end - int(c.tick)))
        if ran <= 0 or _field_clear(c, slot):
            break
    return max(0, before - max(0, int(c.lives(slot))))


# ------------------------------------------------------------------------------------------------------------------
# the player
# ------------------------------------------------------------------------------------------------------------------
@dataclass(slots=True)
class _Cand:
    """One action the burst may take: a recorded item (``item``) or a model-only action (``item`` None)."""

    item: Any
    action: Any  # what the parent submits (ordinal refs for his recorded towers)
    read: Any  # the reading action (sim ids), ("local", ordinal, path), or None (not readable on a clone)
    price: float
    k: int | None  # the placement ordinal it places / acts on
    typ: str
    src: str  # "rec" | "camo" | "menu" | "free" | "sell"
    path: int | None = None


@dataclass(slots=True)
class _Threat:
    t0: int
    kind: str
    cls: str | None
    rbe: float
    react_at: int
    u_spend: float
    band: int = 0
    last_loss: int | None = None
    first_done: bool = False
    next_at: int = 0
    n: int = 0


def _r0(x: Any) -> Any:
    return None if x is None else int(round(float(x)))


class ReactingProPlayer(ProReplayPlayer):
    """His recorded inputs (the parent) plus a defence reacting to his own field (module docstring)."""

    def __init__(self, *, slot: int, gd: Any, dataset: Any, match_id: str, side: str | None = None, seed: int,
                 strongest: bool = False, withhold: bool = False, dry: str | None = None,
                 withdrawals: bool = True, send_lag: int = 0, send_rtt: int | None = None,
                 retime: bool = False) -> None:
        super().__init__(slot=int(slot), gd=gd, dataset=dataset, match_id=str(match_id), side=side,
                         withdrawals=withdrawals, send_lag=send_lag, send_rtt=send_rtt, retime=retime)
        if dry not in (None, "read", "none"):
            raise ValueError(f"dry must be None, 'read' or 'none', got {dry!r}")
        self.seed = int(seed)
        self.strongest = bool(strongest)
        self.withhold = bool(withhold)
        self.dry = dry
        self.name = f"{'strongest' if strongest else 'reacting'}:{match_id}/{self.slot}"
        self._r: Any = None
        self._dtype: Any = None
        self._type_ev: dict = {}
        self._react_init()

    # ------------------------------------------------------------------------------------------------ setup
    def _react_init(self) -> None:
        self._threat: _Threat | None = None
        self._det: Any = None
        self._prev_lives: int | None = None
        self._prev_on_field = False
        self._farm_wait: list[Any] = []
        self._withheld: list[Any] = []
        #: input index -> the release latency of a withheld input: it fires by itself at its (re-timed) due tick + this
        self._wh_at: dict[int, int] = {}
        #: due recorded inputs on a tower whose placement is not issued yet (withheld or a waiting farm), in order
        self._parked: list[Any] = []
        self._ord_type: dict[int, str] = {}
        #: input index -> its recorded (engine) due tick and [retime] its record round and offset; an item's ``tick`` is
        #: moved when it is brought forward or released (:meth:`_rec_due`: the re-timed recorded tick)
        self._rec_tick: dict[int, int] = {}
        self._rec_rr: dict[int, tuple[int | None, int]] = {}
        #: the last ``_recorded_list``: whether the record had a defence purchase left (before the horizon)
        self._rec_left = False
        self.r_skipped_spot = 0
        self._syn = 0
        self._loadout: tuple[str, ...] = ()
        self.r_triggers: list[list[Any]] = []
        self.r_bursts: list[dict[str, Any]] = []
        self.r_threat_log: list[list[Any]] = []
        self.r_held_eco = 0
        self.r_sold = 0
        self.r_forks = 0
        self.r_clone_ok: bool | None = None
        self.r_fallback: str | None = None
        self.r_withheld = 0
        self.r_withheld_released = 0
        self.r_parked = 0
        self.r_redraws = 0
        self.r_redraw_earlier = 0

    def bind_match(self, rollout: Any, slot: int) -> None:
        """The live match (read through clones only) and this player's slot in it (his recorded slot)."""
        if int(slot) != self.slot:
            raise ValueError(f"reacting seat of recorded slot {self.slot} bound to slot {slot}")
        super().bind_match(rollout, slot)
        self._r = rollout

    def reset(self, info: Any) -> None:
        from bloonsim.opponent.instant import RushDetector
        from bloonsim.players.pro import load_records
        from bloonsim.trace import dataset_tables as DT

        super().reset(info)
        self._react_init()
        self._loadout = tuple(info.my_towers)
        for it in self._todo:
            self._rec_tick[int(it.idx)] = int(it.tick)
            self._rec_rr[int(it.idx)] = (it.rnd, int(it.roff))
            if isinstance(it.action, A.PlaceTower) and it.ordinal is not None:
                self._ord_type[int(it.ordinal)] = str(it.action.tower)
        rec = load_records(str(self.dataset))[str(self.match_id)]
        self._dtype, self._type_ev = seat_type(rec, self.slot, gd=self.gd)
        self._det = RushDetector(self.gd, mode="rush", min_cost=DT.RUSH_MIN_COST, income_mult=DT.RUSH_INCOME_MULT,
                                 gap_ticks=DT.RUSH_GAP_TICKS)
        if self.withhold and not self.model_none():
            self._apply_withhold(rec)

    def model_none(self) -> bool:
        """A seat whose type never reacts (family ``none``, ``no_reaction``): under ``withhold`` nothing is withheld
        (his recorded purchases are his schedule) and the validity run leaves him out of the model's lines."""
        return self._dtype is not None and tuple(self._dtype.family)[:1] == ("none",)

    def _apply_withhold(self, rec: dict) -> None:
        """Withhold his recorded defence purchases and defensive power uses inside a recorded rush window against
        him; each fires by itself at its tick + min(:data:`WITHHOLD_RELEASE_Q` of the type's latency cell (round band
        and threat class = ``family`` of the first window that covers it), :data:`WITHHOLD_RELEASE_CAP`), unless the
        model brings it forward first. Not called for a :meth:`model_none` seat."""
        from bloonsim.opponent.types import band_of
        from bloonsim.trace.dataset_tables import rush_events

        off = int(rec.get("tick_offset") or 0)
        wins = [(int(e["first_spawn"]) - off, int(e["window_end"]) - off, band_of(int(e.get("round") or 1)),
                 e.get("family")) for e in rush_events(rec) if int(e["defender"]) == self.slot]
        keep: list[Any] = []
        for it in self._todo:
            w = next((w for w in wins if w[0] <= it.tick <= w[1]), None) \
                if (self._is_def(it) or self._def_power(it.action)) else None
            if w is not None:
                self._withheld.append(it)
                # the window test above is on the record's clock (recorded tick, recorded window); the release is at the
                # re-timed due tick + this latency ([retime], :meth:`_gates`)
                self._wh_at[int(it.idx)] = min(self._dtype.latency_q(w[2], w[3], WITHHOLD_RELEASE_Q),
                                               WITHHOLD_RELEASE_CAP)
            else:
                keep.append(it)
        self._todo = keep
        self.r_withheld = len(self._withheld)

    # ------------------------------------------------------------------------------------------------ parking
    def _unissued(self) -> set[int]:
        """Ordinals whose recorded placement is not handed to the parent yet (withheld, or a farm waiting)."""
        return {int(it.ordinal) for it in list(self._withheld) + list(self._farm_wait)
                if isinstance(it.action, A.PlaceTower) and it.ordinal is not None}

    def _park_or_reopen(self, it: Any, un: set[int] | None = None) -> None:
        un = self._unissued() if un is None else un
        if any(k in un for k in _refs(it.action)):
            self._parked.append(it)
            self._parked.sort(key=lambda x: x.idx)
            self.r_parked += 1
        else:
            self._reopen(it)

    def _gates(self, t: int) -> None:
        """Withheld inputs due by the release rule fire; due recorded inputs on a tower whose placement is not issued
        are parked (the parent would drop them as ``ref`` after its defer cap) and released, in order, once every
        placement they name is resolved (placed, dropped or sold)."""
        if self._withheld:
            keep = []
            for it in self._withheld:
                lat = self._wh_at.get(int(it.idx))
                due = self._due_of(it)  # [retime] None while its record round has not started here
                if lat is not None and due is not None and due + lat <= t:
                    it.tick, it.rnd = t, None
                    self.r_withheld_released += 1
                    self._reopen(it)  # parked below when it names a placement still withheld
                else:
                    keep.append(it)
            if len(keep) != len(self._withheld):
                self._withheld = keep
                un = self._unissued()
                back = [it for it in self._open if any(k in un for k in _refs(it.action))]
                if back:
                    self._open = [it for it in self._open if all(it is not b for b in back)]
                    for it in back:
                        self._park_or_reopen(it, un)
        un = self._unissued()
        if un:
            j = self._qi
            while j < len(self._todo) and self._ready(self._todo[j], t):
                it = self._todo[j]
                if any(k in un for k in _refs(it.action)):
                    self._todo.pop(j)
                    self._take_due(it)
                    self._parked.append(it)
                    self.r_parked += 1
                else:
                    j += 1
            self._parked.sort(key=lambda x: x.idx)
        if self._parked:
            keep = []
            for it in self._parked:
                ks = _refs(it.action)
                if any(k in un or (k not in self._placed and k not in self._sold) for k in ks):
                    keep.append(it)
                else:
                    it.tick, it.rnd = t, None
                    self._reopen(it)
            self._parked = keep

    # ------------------------------------------------------------------------------------------------ classes
    def _typ_of(self, it: Any) -> str | None:
        a = it.action
        if isinstance(a, A.PlaceTower):
            return str(a.tower)
        if isinstance(a, A.UpgradeTower):
            k = _ref_of(a)
            return self._ord_type.get(int(k)) if k is not None else None
        return None

    def _is_farm(self, it: Any) -> bool:
        return isinstance(it.action, (A.PlaceTower, A.UpgradeTower)) and self._typ_of(it) in ECO

    def _is_def(self, it: Any) -> bool:
        if not isinstance(it.action, (A.PlaceTower, A.UpgradeTower)):
            return False
        typ = self._typ_of(it)
        return typ is not None and typ not in ECO

    def _def_power(self, a: Any) -> bool:
        from bloonsim.trace.dataset_tables import DEFENSIVE_POWER_CATEGORIES

        if not isinstance(a, A.ActivatePower) or self.gd is None:
            return False
        pd = self.gd.powers.get(a.power)
        return pd is not None and pd.category in DEFENSIVE_POWER_CATEGORIES

    def _never_acts(self) -> bool:
        return not self.strongest and tuple(self._dtype.family)[:1] == ("none",)

    def _gap(self) -> int:
        if self.strongest:
            return STRONGEST_GAP_TICKS
        return int(self._dtype.reburst_ticks) or DEFAULT_GAP_TICKS

    def _close_window(self) -> int:
        return int(self._dtype.reburst_ticks) or DEFAULT_GAP_TICKS

    # ------------------------------------------------------------------------------------------------ act
    def act(self, obs: Any) -> Sequence[Any]:
        if not obs.match_over:
            t = int(obs.tick)
            self._observe_round(obs)  # [retime] before the gates read the round clock
            if self.dry != "none":
                self._watch(obs, t)
            if self.dry is None:
                self._farm_gate(obs, t)
            if self.dry != "none":
                self._gates(t)
        return super().act(obs)

    def _pending(self) -> float:
        return float(sum(s.cost for s in self._sent))

    def _watch(self, obs: Any, t: int) -> None:
        """Triggers, the threat's clock, the bursts."""
        r = self._r
        lives = int(obs.me.lives or 0)
        on_field = bool(r is not None and (r.sent_alive(self.slot) or r.queue_len(self.slot) > 0))
        income = float(r.income(1 - self.slot)) if r is not None else 0.0
        self._det.observe(obs, income)
        ev = self._det.take(t, round_=int(obs.round))
        lost_now = self._prev_lives is not None and lives < self._prev_lives
        leak = lost_now and (on_field or self._prev_on_field)
        self._prev_lives, self._prev_on_field = lives, on_field
        if self._threat is not None and lost_now:
            self._threat.last_loss = t
        th0 = self._threat
        if ev is not None:
            self._trigger(obs, t, "rush", tuple(ev.waves), float(ev.rbe), float(ev.cost))
        elif leak:
            self._trigger(obs, t, "leak", self._field_waves(obs), None, None)
        if leak and th0 is not None and self._threat is th0 and not th0.first_done:
            self._redraw(th0, t)
        th = self._threat
        if th is None:
            return
        if not th.first_done:
            if t >= th.react_at:
                self._burst(obs, t, first=True)
            return
        if t < th.next_at:
            return
        gap = self._gap()
        if th.last_loss is not None and th.last_loss > t - gap:
            self._burst(obs, t, first=False)
        elif th.last_loss is None or t - th.last_loss >= self._close_window():
            self._close(t, "quiet")
        if self._threat is not None:
            self._threat.next_at = t + gap

    def _field_waves(self, obs: Any) -> tuple[str, ...]:
        """The bloonsets of our waves on his field now (the detector's cluster, else the observation's)."""
        c = getattr(self._det, "cluster", None) or []
        if c:
            return tuple(str(x[2]) for x in c)
        return tuple(str(e[1]) for e in (obs.own_field_sends or ()) if e[1])

    def _trigger(self, obs: Any, t: int, kind: str, waves: tuple[str, ...], rbe: float | None,
                 cost: float | None) -> None:
        from bloonsim.opponent.humanreact import threat_class
        from bloonsim.opponent.instant import send_rbe
        from bloonsim.opponent.policy import stream
        from bloonsim.opponent.types import band_of

        try:
            cls = threat_class(waves, self.gd) if waves else None
        except KeyError:
            cls = None
        if rbe is None:
            rbe = 0.0
            for w in waves:
                try:
                    rbe += float(send_rbe(self.gd, w))
                except KeyError:
                    pass
        th = self._threat
        self.r_triggers.append([t, kind, cls, _r0(rbe), _r0(cost), th is not None])
        if th is not None:
            th.rbe = max(th.rbe, float(rbe))
            if kind == "leak":
                th.last_loss = t
            return
        if self._never_acts():
            return
        band = band_of(int(obs.round))
        s = stream(self.seed, f"league.react.{t}")
        u_lat, u_spend = s.random(), s.random()
        delay = self._delay(band, cls, u_lat)
        self._threat = _Threat(t0=t, kind=kind, cls=cls, rbe=float(rbe), react_at=t + int(delay), u_spend=u_spend,
                               band=band, last_loss=t if kind == "leak" else None)

    def _delay(self, band: int, cls: str | None, u: float) -> int:
        """A reaction delay from the type's latency cell: ``strongest`` its 10th percentile; else the draw ``u``
        clipped to the cell's :data:`DELAY_CLIP_Q` percentiles."""
        t = self._dtype
        if self.strongest:
            return t.latency_q(band, cls, STRONGEST_LATENCY_Q)
        lo, hi = (t.latency_q(band, cls, q) for q in DELAY_CLIP_Q)
        return max(lo, min(hi, t.latency_draw(band, cls, u)))

    def _redraw(self, th: _Threat, t: int) -> None:
        """A life lost to our wave while the reaction is pending: a new delay from the same cell counted from now
        (seeded ``league.react.leak.<tick>``); the earlier reaction tick wins (a leak only brings it forward)."""
        from bloonsim.opponent.policy import stream

        at = t + self._delay(th.band, th.cls, stream(self.seed, f"league.react.leak.{t}").random())
        self.r_redraws += 1
        if at < th.react_at:
            th.react_at = at
            self.r_redraw_earlier += 1

    def _close(self, t: int, why: str) -> None:
        th = self._threat
        if th is not None:
            self.r_threat_log.append([th.t0, t, th.kind, th.cls, th.react_at - th.t0, th.n, why])
        self._threat = None

    # ------------------------------------------------------------------------------------------------ economy
    def _farm_cap(self) -> int:
        return int(FARM_GATE_MAX_TICKS) if FARM_GATE_MAX_TICKS is not None else self._close_window()

    def _farm_gate(self, obs: Any, t: int) -> None:
        """His due farm purchases wait in recorded order under a threat (:data:`FARM_GATE_LIMITED`: only between the
        threat's opening and its first burst, at most :data:`FARM_GATE_MAX_TICKS` past the recorded tick), and until
        the cash is there."""
        th = self._threat
        hold = th is not None and not (FARM_GATE_LIMITED and th.first_done)
        j = self._qi
        while j < len(self._todo) and self._ready(self._todo[j], t):
            it = self._todo[j]
            if self._is_farm(it):
                self._todo.pop(j)
                self._take_due(it)
                self._farm_wait.append(it)
                if hold:
                    self.r_held_eco += 1
            else:
                j += 1
        back = [it for it in self._open if self._is_farm(it) and t - it.tick >= self.max_defer_ticks]
        if back:  # about to be dropped for cash by the parent: it waits here instead
            self._open = [it for it in self._open if all(it is not b for b in back)]
            self._farm_wait = sorted(self._farm_wait + back, key=lambda x: x.idx)
        if not self._farm_wait:
            return
        cap = self._farm_cap()
        cash = float(obs.me.cash or 0.0) - self._pending()
        while self._farm_wait:
            it = self._farm_wait[0]
            if hold and not (FARM_GATE_LIMITED and t - self._rec_due(it) >= cap):
                return
            act, why = self._resolve(it.action)
            if why in (None, "dead", "sold", "sub_gone"):
                if why is None:
                    cost, w = self._cost(obs, act)
                    if w is not None or cost > cash + 1e-6:
                        return
                    cash -= cost
                self._farm_wait.pop(0)
                it.tick, it.rnd = t, None
                self._reopen(it)  # (a dead / sold tower: the parent drops it)
                continue
            return  # its tower is not placed yet

    # ------------------------------------------------------------------------------------------------ reading
    def _read(self, actions: Sequence[Any]) -> int | None:
        """:func:`lives_lost_if` on the live match (None: no reading, the fallback)."""
        r = self._r
        if r is None:
            self.r_fallback = "unbound"
            return None
        if self.r_fallback is not None:
            return None
        try:
            h0 = r.state_hash() if r.is_native else None
            n = lives_lost_if(r, self.slot, actions)
            if h0 is not None:
                ok = r.state_hash() == h0
                self.r_clone_ok = ok if self.r_clone_ok is None else (self.r_clone_ok and ok)
        except Exception as e:  # noqa: BLE001 - the stated fallback: no reading from here on
            self.r_fallback = f"clone: {type(e).__name__}: {e}"[:200]
            return None
        self.r_forks += 1
        return n

    def _state(self) -> Any:
        """His match as a ``MatchState`` (a clone's export: the live match is not exported here)."""
        if self._r is None:
            return None
        try:
            return self._r.clone().state
        except Exception:  # noqa: BLE001
            return None

    # ------------------------------------------------------------------------------------------------ lists
    def _remaining(self) -> list[Any]:
        """His recorded inputs not yet due (and the withheld and parked ones), in recorded order."""
        return sorted(list(self._todo[self._qi:]) + list(self._withheld) + list(self._parked), key=lambda x: x.idx)

    def _up_price(self, typ: str, path: int, tier: int, rnd: int) -> float | None:
        td = self.gd.towers.get(typ)
        if td is None or not 0 <= path < len(td.upgrade_prices):
            return None
        prices = td.upgrade_prices[path]
        return self._price(float(prices[tier]), rnd) if 0 <= tier < len(prices) else None

    def _spot_blocked(self, ms: Any, a: Any, typ: str, sold_later: set[int], rev: dict[int, int]) -> bool:
        """The placement ``a`` would overlap one of his towers that his record sells later (the spot frees only then)."""
        if not SKIP_SPOT_SOLD_LATER or ms is None or not sold_later:
            return False
        try:
            from bloonsim.engine.placement import can_place

            side = ms.sides[self.slot]
            chk = can_place(side, self.gd, str(side.map_name), typ, float(a.x), float(a.y))
        except Exception:  # noqa: BLE001 - no check: the old rule (listed)
            return False
        return (not chk.ok and chk.reason == "overlap" and chk.blocking_tower is not None
                and rev.get(int(chk.blocking_tower)) in sold_later)

    def _recorded_list(self, obs: Any, ms: Any = None) -> list[_Cand]:
        """His remaining recorded defence purchases, in recorded order, priced along the list, up to the first one
        recorded more than :data:`BRING_FORWARD_TICKS` after now. A placement on a spot held by a tower his record sells
        later is left out with its upgrades (they stay for their recorded ticks). Sets ``_rec_left``: the record had
        a defence purchase left at all."""
        board = {int(tv.id): tv for tv in obs.my_board.towers or () if tv.kind == "tower"}
        tiers: dict[int, list[int]] = {}
        in_list: set[int] = set()
        out: list[_Cand] = []
        rnd = int(obs.round)
        rem = self._remaining()
        sold_later = {int(k) for it in rem if isinstance(it.action, A.SellTower)
                      for k in [_ref_of(it.action)] if k is not None}
        rev = self._rev() if sold_later else {}
        skip: set[int] = set()
        self._rec_left = False
        for it in rem:
            if not self._is_def(it):
                continue
            a = it.action
            typ = str(self._typ_of(it))
            if isinstance(a, A.PlaceTower):
                k = int(it.ordinal)
                td = self.gd.towers.get(typ)
                if td is None or k in self._placed:
                    continue
                if self._spot_blocked(ms, a, typ, sold_later, rev):
                    skip.add(k)
                    self._rec_left = True
                    self.r_skipped_spot += 1
                    continue
                tiers[k] = [0, 0]
                in_list.add(k)
                out.append(_Cand(it, a, dataclasses.replace(a, rng_state=None),
                                 self._price(float(td.base_cost), rnd), k, typ, "rec"))
                continue
            k = int(_ref_of(a))  # type: ignore[arg-type]
            if k in self._sold or self._placed.get(k, 0) is None:
                continue  # the parent drops it
            if k in skip:
                continue  # its placement waits for the spot: the upgrade stays for its recorded tick
            read = None
            if k in in_list:
                read = ("local", k, int(a.path))
            elif k in self._placed:
                sim = int(self._placed[k])  # type: ignore[arg-type]
                tv = board.get(sim)
                if tv is None:
                    continue
                if k not in tiers:
                    tiers[k] = [int(tv.p1), int(tv.p2)]
                read = A.UpgradeTower(sim, int(a.path))
            tr = tiers.setdefault(k, [0, 0])
            p = int(a.path)
            if p not in (0, 1):
                continue
            price = self._up_price(typ, p, tr[p], rnd)
            if price is None:
                continue
            tr[p] += 1
            out.append(_Cand(it, a, read, price, k, typ, "rec", p))
        if out:
            self._rec_left = True
        if BRING_FORWARD_TICKS is not None:
            lim = int(obs.tick) + int(BRING_FORWARD_TICKS)
            for i, c in enumerate(out):
                if self._rec_due(c.item) > lim:
                    return out[:i]
        return out

    def _rec_due(self, it: Any) -> int:
        """His recorded due tick of ``it`` on the simulator's clock ([retime]: the re-timed tick, projected while its
        round has not started; without re-timing the recorded tick); an item not in the record (model-only): its
        tick."""
        i = int(it.idx)
        if i not in self._rec_tick:
            return int(it.tick)
        rnd, roff = self._rec_rr.get(i, (None, 0))
        return self._proj(self._rec_tick[i], rnd, roff)

    def _rev(self) -> dict[int, int]:
        return {int(v): int(k) for k, v in self._placed.items() if v is not None and k not in self._sold}

    def _menu_list(self, ms: Any) -> list[_Cand]:
        """The type's menu (``policy.menu_for``) when his record has no defence purchase left."""
        from bloonsim.opponent.policy import menu_for

        if ms is None:
            return []
        m = menu_for(ms, self.slot, self.gd, loadout=self._loadout)
        rev = self._rev()
        towers = ms.sides[self.slot].towers
        ups: list[_Cand] = []
        for _rank, price, act in m.upgrades:
            sim = int(act.tower_id)
            k = rev.get(sim)
            parent = A.UpgradeTower(-(k + 1), int(act.path)) if k is not None else act
            typ = str(towers[sim].type_name) if sim in towers else "?"
            ups.append(_Cand(None, parent, act, float(price), k, typ, "menu", int(act.path)))
        news = [_Cand(None, act, act, float(price), None, str(act.tower), "menu") for price, act in m.new_towers]
        order = [f for f in self._dtype.family if f in ("upgrade", "new_tower")] or ["upgrade", "new_tower"]
        out: list[_Cand] = []
        for f in order:
            out += ups if f == "upgrade" else news
        return out

    def _field_fix(self, obs: Any, ms: Any, cands: list[_Cand], spendable: float) -> list[_Cand]:
        """Camo / lead on his field that nothing he has or brings forward pops: the first purchase of the list that
        does (with its tower's earlier steps of the list) goes first; else the cheapest loadout tower that does."""
        from bloonsim.opponent.instant import field_props, tower_pops

        fld = field_props(obs)
        if fld is None or not (fld[0] or fld[1]):
            return cands
        props = [tower_pops(self.gd, tv.type_name, int(tv.p1), int(tv.p2)) for tv in obs.my_board.towers or ()
                 if tv.kind == "tower" and tv.type_name not in ECO]
        board = {int(tv.id): tv for tv in obs.my_board.towers or () if tv.kind == "tower"}

        def walk(cs: Sequence[_Cand]) -> list[Any]:
            tiers: dict[Any, list[int]] = {}
            out = []
            for i, c in enumerate(cs):
                key = c.k if c.k is not None else ("menu", i)
                if key not in tiers:
                    sim = self._placed.get(c.k) if c.k is not None else None
                    tv = board.get(int(sim)) if sim is not None else None
                    tiers[key] = [int(tv.p1), int(tv.p2)] if tv is not None else [0, 0]
                if c.path is not None:
                    tiers[key][c.path] += 1
                out.append(tower_pops(self.gd, c.typ, *tiers[key]) if c.typ in self.gd.towers else None)
            return out

        aff, tot = [], 0.0
        for c in cands:
            if tot + c.price > spendable + 1e-6:
                break
            aff.append(c)
            tot += c.price
        have = [p for p in props + walk(aff) if p is not None]
        need_camo = fld[0] and not any(p[0] for p in have)
        need_lead = fld[1] and not any(p[1] for p in have)
        if not (need_camo or need_lead):
            return cands
        for i, p in enumerate(walk(cands)):
            if p is not None and ((need_camo and p[0]) or (need_lead and p[1])):
                key = cands[i].k
                steps = [j for j in range(i + 1) if j == i or (key is not None and cands[j].k == key)]
                front = [dataclasses.replace(cands[j], src="camo") for j in steps]
                return front + [c for j, c in enumerate(cands) if j not in steps]
        if ms is None:
            return cands
        from bloonsim.opponent.policy import menu_for

        m = menu_for(ms, self.slot, self.gd, loadout=self._loadout)
        best = None
        for price, act in m.new_towers:
            p = tower_pops(self.gd, str(act.tower), 0, 0) if str(act.tower) not in ECO else None
            if p is not None and ((need_camo and p[0]) or (need_lead and p[1])):
                if best is None or float(price) < best[0]:
                    best = (float(price), act)
        if best is None:
            return cands
        return [_Cand(None, best[1], best[1], best[0], None, str(best[1].tower), "camo")] + cands

    def _free(self, obs: Any, ms: Any, th: _Threat) -> list[_Cand]:
        """Tower Boost, Red Hot Spikes, other defensive powers, abilities (module docstring); none unless
        :data:`REACT_POWERS` or ``strongest``."""
        from bloonsim.opponent.policy import _power_menu

        if not (REACT_POWERS or self.strongest):
            return []
        t = self._dtype
        ready = {pv.power for pv in (obs.me.powers or ()) if int(pv.uses_left) > 0 and float(pv.ready_in) <= 0.0}
        boost, spikes, other = _power_menu(ms, self.slot, self.gd) if ms is not None else (None, None, ())
        rem = [it for it in self._remaining() if isinstance(it.action, A.ActivatePower)]
        out: list[_Cand] = []

        def add(name: str, new: Any) -> None:
            if name not in ready or any(c.typ == name for c in out):
                return
            it = next((x for x in rem if x.action.power == name), None)
            if it is not None:
                out.append(_Cand(it, it.action, it.action, 0.0, None, name, "free"))
            elif new is not None:
                out.append(_Cand(None, new, new, 0.0, None, name, "free"))

        if self.strongest or t.fires_boost(th.rbe):
            add(TOWER_BOOST, boost if boost is not None else A.ActivatePower(TOWER_BOOST))
        if self.strongest or t.spikes:
            add(RED_HOT_SPIKES, spikes)
        if self.strongest or t.powers:
            for a in other:
                add(str(a.power), a)
        if (self.strongest or t.abilities) and ms is not None:
            from bloonsim.fork.killfinder import _ability_actions

            for a in _ability_actions(ms, self.gd, self.slot, ready_only=True):
                out.append(_Cand(None, a, a, 0.0, None, "ability", "free"))
        return out

    # ------------------------------------------------------------------------------------------------ burst
    def _burst(self, obs: Any, t: int, *, first: bool) -> None:
        th = self._threat
        assert th is not None
        th.n += 1
        if first:
            th.first_done = True
            th.next_at = t + self._gap()
        rec: dict[str, Any] = {"tick": t, "round": int(obs.round), "n": th.n, "trigger": th.t0}
        lost0 = self._read(())
        rec["reading"] = lost0
        if lost0 == 0:
            self.r_bursts.append(rec)
            self._close(t, "holds")
            return
        if self.dry == "read":
            self.r_bursts.append(rec)
            return
        ms = self._state()
        cash = max(0.0, float(obs.me.cash or 0.0) - self._pending())
        death = lost0 is not None and lost0 >= int(obs.me.lives or 0)
        sell_ok = self.strongest or (bool(self._dtype.sells) and first
                                     and (death or not REACT_SELL_ONLY_ON_DEATH))
        all_in = DEATH_ALL_IN and death  # no spend fraction, no prefix search
        rec["death"] = death
        rev = self._rev()
        sells: list[tuple[float, int, int]] = []  # (value, sim id, ordinal)
        if ms is not None:
            from bloonsim.opponent.policy import _sell_menu

            for v, act in _sell_menu(ms, self.slot, self.gd):
                k = rev.get(int(act.tower_id))
                if k is not None:
                    sells.append((float(v), int(act.tower_id), k))
        sellable = sum(v for v, _s, _k in sells)
        if all_in or self.strongest:
            frac = 1.0
        else:
            lo, hi = SPEND_CLIP_Q
            frac = float(self._dtype.spend_draw(max(float(lo), min(float(hi), th.u_spend))))
        if REACT_SELL_ONLY_ON_DEATH:
            budget = frac * (cash + (sellable if sell_ok else 0.0))
        else:
            budget = frac * (cash + (sellable if (first or self.strongest) else 0.0))
        spendable = budget if sell_ok else min(budget, cash)
        cands = self._recorded_list(obs, ms)
        if not cands and not (BRING_FORWARD_TICKS is not None and self._rec_left):
            cands = self._menu_list(ms)
            rec["menu"] = True
        cands = self._field_fix(obs, ms, cands, spendable)
        aff: list[_Cand] = []
        tot = 0.0
        for c in cands:
            if tot + c.price > spendable + 1e-6:
                break
            aff.append(c)
            tot += c.price
        free = self._free(obs, ms, th) if (first or self.strongest) else []

        def sells_for(n: int) -> list[tuple[float, int, int]]:
            if not sell_ok:
                return []
            deficit = sum(c.price for c in aff[:n]) - cash
            out = []
            for s in sells:
                if deficit <= 1e-6:
                    break
                out.append(s)
                deficit -= s[0]
            return out

        def reads(n: int) -> list[Any]:
            out: list[Any] = [c.read for c in free if c.read is not None]
            out += [A.SellTower(sim) for _v, sim, _k in sells_for(n)]
            pos: dict[int, int] = {}
            for c in aff[:n]:
                r = c.read
                if r is None:
                    continue
                if isinstance(r, tuple):
                    if r[1] in pos:
                        out.append(A.UpgradeTower(LocalRef(pos[r[1]]), int(r[2])))  # type: ignore[arg-type]
                    continue
                if isinstance(r, A.PlaceTower) and c.k is not None:
                    pos[c.k] = len(out)
                out.append(r)
            return out

        memo: dict[int, int | None] = {}

        def lost(n: int) -> int | None:
            if n not in memo:
                memo[n] = lost0 if (n == 0 and not free) else self._read(reads(n))
            return memo[n]

        N = len(aff)
        full = lost(N)
        n = N
        if full is not None and N > 0 and not all_in:
            lo, hi = 0, N
            while lo < hi:
                mid = (lo + hi) // 2
                v = lost(mid)
                if v is not None and v <= full + TOLERANCE_LIVES:
                    hi = mid
                else:
                    lo = mid + 1
            n = lo
        chosen = aff[:n]
        sold = sells_for(n)
        rec.update({"cash": _r0(cash), "budget": _r0(budget), "frac": round(frac, 3), "lost_full": full,
                    "lost_chosen": lost(n) if n != N else full, "listed": len(cands), "affordable": N})
        for c in free:
            self._issue(c, t)
        for v, sim, k in sold:
            self._issue(_Cand(None, A.SellTower(-(k + 1)), None, 0.0, k, self._ord_type.get(k, "?"), "sell"), t)
            self.r_sold += 1
        for c in chosen:
            self._issue(c, t)
        rec["free"] = [c.typ for c in free]
        rec["sold"] = [[self._ord_type.get(k, "?"), _r0(v)] for v, _s, k in sold]
        rec["bought"] = [[c.typ, c.path, _r0(c.price), c.src] for c in chosen]
        rec["cost"] = _r0(sum(c.price for c in chosen))
        self.r_bursts.append(rec)

    def _issue(self, c: _Cand, t: int) -> None:
        """Hand one action to the parent's open list: a recorded item brought forward, or a new item."""
        it = c.item
        if it is not None:
            for lst, start in ((self._todo, self._qi), (self._withheld, 0), (self._parked, 0)):
                for i in range(start, len(lst)):
                    if lst[i] is it:
                        lst.pop(i)
                        it.tick, it.rnd = t, None
                        self._reopen(it)
                        return
            return  # already handed over
        self._reopen(_Item(idx=_SYN_BASE + self._syn, tick=t, action=c.action))
        self._syn += 1

    # ------------------------------------------------------------------------------------------------ report
    def react_stats(self) -> dict[str, Any]:
        t = self._dtype
        return {"type": t.name if t is not None else None, "type_source": self._type_ev.get("source"),
                "type_evidence": dict(self._type_ev), "strongest": self.strongest, "withhold": self.withhold,
                "model": "none" if self.model_none() else "reacting",
                "withheld": self.r_withheld, "withheld_left": len(self._withheld),
                "withheld_released": self.r_withheld_released, "parked": self.r_parked,
                "parked_left": len(self._parked), "redraws": self.r_redraws,
                "redraw_earlier": self.r_redraw_earlier, "dry": self.dry,
                "triggers": [list(x) for x in self.r_triggers], "bursts": [dict(b) for b in self.r_bursts],
                "threats": [list(x) for x in self.r_threat_log]
                + ([[self._threat.t0, None, self._threat.kind, self._threat.cls,
                     self._threat.react_at - self._threat.t0, self._threat.n, "open"]] if self._threat else []),
                "held_eco": self.r_held_eco, "eco_waiting": len(self._farm_wait), "sold": self.r_sold,
                "skipped_spot": self.r_skipped_spot,
                "forks": self.r_forks, "clone_ok": self.r_clone_ok, "fallback": self.r_fallback}

    def stats(self) -> dict[str, Any]:
        s = super().stats()
        s["react"] = self.react_stats()
        return s


__all__ = ["ECO", "KINDS", "LocalRef", "ReactingProPlayer", "TOLERANCE_LIVES", "lives_lost_if", "seat_type"]
