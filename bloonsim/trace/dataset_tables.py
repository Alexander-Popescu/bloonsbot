"""Derived tables and opponent priors from the real-match dataset (:mod:`bloonsim.trace.dataset`).

Input: the match records of ``matches.jsonl``. Output (``tables.json``, ``priors.json``), all grouped by
``"<mode>/<ruleset>"`` (``Arena/Default`` for ordinary Battles TV matches; ``Arena/Speed_Bananza`` is a different
economy and is never pooled with it):

* ``send_timing[map][round]`` (and ``"*"`` over maps): sends, sender-rounds, ticks after the round start
  (quantiles of every send and of each sender-round's first send), spacing between a player's consecutive sends in
  the round, bloonset counts, camo / regen / Bloon-Boost-covered fractions, cost per sender-round.
* ``rushes``: every rush event (definition below) with its composition, family, the sender's income and cash, the
  defender's lives before / after and whether they held, and the defender's response (defensive actions after the
  first rush bloon spawned, the reaction delay, powers used).
* ``reaction``: the human reaction delay distribution (first defensive action after a rush's first spawn) next to
  the baseline gap between defensive actions outside rushes.
* ``openings[map]``: the first ``OPENING_N`` placements per player (tower, position, tick, round), the upgrades on
  them before round ``OPENING_ROUNDS``, and counts of opening keys (first three tower types).
* ``powers``: per power, uses with round and ticks after the round start; per category.
* ``eco[map][round]``: income, cash, board value and lives at the round start, sends and eco gained per round.
* ``farms``: per player farms, tiers, banks, Monkey Farmers, farm sells, collections per round.
* ``placements``: one row per recorded ``PlaceTower`` (:func:`placements`, the pro spot book's input,
  ``docs/data/PRO_DATA_TO_DEFAULTS.md`` section 2.2): position, round, cash before, the tower's tiers
  at the end of every round it stood, sale, final tiers, targeting modes in order, the player's weight.
* ``sequences``: one row per player (:func:`sequences`, the pro lines' input, section 3.1): the merged purchase
  sequence (place / upgrade / sell / target in order, each with round, dt, cash and income before), the purchase key
  (``T:<tower>`` / ``U:<ordinal>.<path>``, first :data:`SEQUENCE_KEY_N`), the eco sends and sends per round.

Player filter (``build_tables(recs, rank_max=N)``): only players whose leaderboard rank (``players[slot].rank``,
the auto-recorder's attribution) is at most ``N`` contribute rows (placements, sequences, openings, farms, eco,
send timing, powers, the rushes they sent and the reactions they made); a match with no such player is left out.
``rank_max=None`` (the default) keeps every human player. [pwf] A match whose sends are not attributed to a sender
(Play With Fire: every wave also enters the sender's own field, :func:`sends_attributed`) is left out of every send,
rush and reaction table and prior; its placements, upgrades, abilities and powers stay in. Weight of a player's rows (section 2.2): the winner's
:data:`WEIGHT_WINNER`, the loser's :data:`WEIGHT_LOSER`, both :data:`WEIGHT_UNKNOWN` when ``result.winner`` is None.

Rush (``RUSH_*``): a cluster of one player's sends with gaps of at most ``RUSH_GAP_TICKS`` whose total cost is at
least ``max(RUSH_MIN_COST, RUSH_INCOME_MULT x the sender's income before the first send)``. Its ``family`` is the
coarse class of the bloon that carries the largest share of its cost (:data:`FAMILIES`). The defender's lives
``before`` are those at the first send, ``after`` the minimum until ``RUSH_WINDOW_TICKS`` after the last rush wave
finished spawning (natural-round leaks in that window count too). The reaction delay is measured from the first
spawn of a rush wave on the defender's track (the wave reaching the head of the sent queue) to the defender's first
defensive action (:data:`DEFENSIVE_TYPES`; eco sends are not reactions).

Priors (``priors.json``, :class:`OpponentPriors`): ``rush_rate`` (P(a rush of family f starts in round r | the
sender's income and cash at the round start); one outcome per sender-round, the family of its costliest rush or
none; additive smoothing and back-off from (round bucket, income
bucket, cash bucket) to (round bucket, income bucket) to (round bucket) to all rounds), ``rush_size`` (rush cost
in units of the sender's income and of its cash; ``cash_over_income`` = the sender's cash at the rush over its
income; ``bank_payouts`` / ``bank_rate`` = the bank-up before the rush, extracted from the match record's sends by
:func:`_bank_up`: payouts since the sender's last eco send and the share of income banked over them; read by
``opponent.cash_model.OpponentCashModel.from_priors``),``reaction_delay`` (empirical quantiles plus a log-normal fit) and
``opening_clusters`` (smoothed frequencies per map). Consumers: the belief / opponent model and the priced
insurance rule (ROADMAP B6) read ``p_rush`` and ``rush_size``; evaluation and rollouts sample ``reaction_delay``.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
from numpy.random import Generator  # the caller's seeded generator; this module never creates or seeds one

#: 2: placements, sequences, per-group ``slots`` and ``rank_max``; 3: ``duplicates`` (later recordings of one match
#: are left out of the tables, :func:`duplicates`); 4: ``sends_unattributed`` (Play With Fire matches stay out of the
#: send / rush / reaction tables, :func:`sends_attributed`); 5: replay records (``battles_tv_replay``, a traced
#: match's replay is a duplicate of the trace), ``pro_rooms`` / ``room_excluded`` (the pro-room filter); 6: a
#: ``sequences`` place step carries the recorded ``x`` / ``y`` (``prolines`` puts the pro's spot on the line)
TABLES_VERSION = 6
RUSH_GAP_TICKS = 180
RUSH_MIN_COST = 250.0
RUSH_INCOME_MULT = 1.0
RUSH_WINDOW_TICKS = 1800
#: an eco send: income change per dollar at least this (= ``bounds.json`` lenient ``eco_send_min_ratio``; plain
#: Red..Rainbow sets 0.04, WhiteSpaced 0.033, Zebra / Lead groups and camo / regrow below)
ECO_SEND_MIN_RATIO = 0.035
#: ticks between income payouts (6 s at 60 ticks/s): the unit of ``payouts_since_eco_send``
PAYOUT_TICKS = 360
#: Bloon power uses within this many ticks of a send mark it as boosted
BOOST_WINDOW_TICKS = 720
OPENING_N = 5
OPENING_ROUNDS = 6
DEFENSIVE_TYPES = ("PlaceTower", "UpgradeTower", "SellTower", "SetTargeting", "UseAbility", "TowerCommand",
                   "ActivatePower")
#: power categories that defend (a Bloon / Economy / Sabotage power is not a reaction to a rush)
DEFENSIVE_POWER_CATEGORIES = ("Tower", "Track")
FAMILIES = ("RBG", "YP", "BWZ", "Lead", "Rainbow", "Ceramic", "Blimp")
_FAMILY_OF = {"Red": "RBG", "Blue": "RBG", "Green": "RBG", "Yellow": "YP", "Pink": "YP", "Black": "BWZ",
              "White": "BWZ", "Zebra": "BWZ", "Lead": "Lead", "Rainbow": "Rainbow", "Ceramic": "Ceramic",
              "MOAB": "Blimp", "BFB": "Blimp", "ZOMG": "Blimp", "DDT": "Blimp", "BAD": "Blimp"}
ROUND_BUCKETS = ((1, 5), (6, 10), (11, 15), (16, 20), (21, 25), (26, 30), (31, 999))
INCOME_EDGES = (300.0, 500.0, 800.0, 1200.0)
CASH_EDGES = (500.0, 1500.0, 4000.0)
QUANTILES = (0.1, 0.25, 0.5, 0.75, 0.9)
#: maps the decision layer plays (decision/arena.py MAPS, archived at archive/eval_harness/) plus the other competitive maps (tools/diff_streams.py)
COVERAGE_MAPS = ("park", "the_rift", "offside", "shipwreck", "hydro_dam", "cards", "temple", "swamp", "inlets",
                 "airfield", "mine", "interchange")
#: player kinds that are real humans (``battles_tv_replay``: a record built from a Battles TV replay file,
#: ``bloonsim.replay.record``)
HUMAN_KINDS = ("battles_tv", "private", "battles_tv_replay")
#: [pro-modes] game modes that are never pro ladder data whatever the room says (Card Battle and Defense have their
#: own rooms named after the arenas, e.g. CardBattle_Ceramic)
NON_PRO_MODES = ("CardBattle", "Defense")
REPLAY_KIND = "battles_tv_replay"
#: [zomg-only] THE definition of a pro room (owner 2026-11-13: only ZOMG-arena matches are pro reference): a record is
#: pro when its room NAME (``room.name``, recorder v8 / the replay file's metadata) equals one of these strings
#: exactly (case and spelling as the data names them: ``"ZOMG"`` is the ZOMG Superdome room; ``"ZOMG_Club"``,
#: ``"BFB"``, ``"BFB_Club"``, ``"Current_Tournament"``, the boss rooms are not). A record without a room name is
#: "room unknown" (:func:`room_is_pro` None) and never pro. Same set as ``league.paths.POOL_ROOMS``.
PRO_ROOMS_EXACT: tuple[str, ...] = ("ZOMG",)
#: :data:`PRO_ROOMS_EXACT` as a comma list (CLI defaults; the ``pro_rooms`` field the built tables carry)
PRO_ROOMS = ",".join(PRO_ROOMS_EXACT)
#: [pro-rooms] LEGACY (the harvester's word rule, ``bloonsim.btv.session.PRO_ROOM_WORDS``, pinned by a test; only the
#: harvest decides with it which replays to fetch): a record whose ``room`` name + icon holds one of these words
#: (case-insensitive): the boss arenas, ZOMG Superdome, BFB Colosseum and tournaments (user 2026-10-29). Reachable in
#: :func:`room_is_pro` only through its explicit ``words=`` argument; no pro table is built with it since
#: [zomg-only].
PRO_ROOM_WORDS = "boss,zomg,bfb,bloonarius,dreadbloon,lych,phayze,vortex,blastapopoulos,tournament"
#: [pro-openings] the boss arenas among the pro rooms (boss rounds the sim does not model): left out of everything
#: economic, the pro openings (``loadout.prolines build``) and the loadout table (``loadout.loadouts build``); owner
#: decision 2026-11-01 (normal rules), the boss exclusion being the coordinator's reading of it, to confirm. Matched
#: as words (:func:`room_is_pro` with ``words=`` these); [zomg-only] no boss room is a pro room any more, so the
#: exclusion drops nothing while :data:`PRO_ROOMS_EXACT` is ``("ZOMG",)``
BOSS_ROOM_WORDS = "boss,bloonarius,dreadbloon,lych,phayze,vortex,blastapopoulos"
#: "pro" = a top-100 leaderboard player at recording time (the auto-recorder's rule)
PRO_RANK_MAX = 100
#: row weights by the match result (section 2.2 of docs/data/PRO_DATA_TO_DEFAULTS.md)
WEIGHT_WINNER = 1.0
WEIGHT_LOSER = 0.25
WEIGHT_UNKNOWN = 0.5
#: purchases in a sequence's purchase key (section 3.2)
SEQUENCE_KEY_N = 12
_STEP_KINDS = {"PlaceTower": "place", "UpgradeTower": "upgrade", "SellTower": "sell", "SetTargeting": "target"}
#: [dedupe] the same replay recorded twice (Battles TV dreadbloon 152830 / 230343, 2026-10-27): the two mirror
#: recordings have the same players, map, rules and loadouts, but events land a few ticks apart (network message
#: timing; 2717 vs 2708 decisions, 221 vs 220 placements), so records are compared with tolerances, not fingerprints.
#: First / last recorded tick within this many ticks of each other:
DUP_TICK_TOL = 600
#: and at least this share of the (player, placement / upgrade / send) multiset in common (of the larger one)
DUP_MIN_OVERLAP = 0.95
#: [pwf] rule files whose sends also enter the sender's own field (``Modes/PlayWithFire.mode``:
#: ``BloonSpawnSendToSelf: true``): both receivers' queues get every wave, so a wave's sender is not known
SEND_TO_SELF_RULES = ("Modes/PlayWithFire",)


def _rule_stem(rule: str) -> str:
    r = str(rule)
    return r[:-len(".mode")] if r.endswith(".mode") else r


def rules_attribute_sends(rules: Iterable[str] | None) -> bool:
    """[pwf] Whether a match with these recorded rule files (the setup record's ``rules``) attributes every sent
    wave to one sender: False when a rule sends to self (:data:`SEND_TO_SELF_RULES`)."""
    return not any(_rule_stem(r) in SEND_TO_SELF_RULES for r in (rules or ()))


def sends_attributed(rec: dict[str, Any]) -> bool:
    """[pwf] The record's ``sends_attributed`` (records before it: from its ``rules``). A match whose sends are not
    attributed (Play With Fire) is left out of every send / rush / reaction table and prior (``send_timing``,
    ``rushes``, ``reaction``, the eco table's send columns, the sequences' ``eco_sends`` / ``sends_by_round``,
    ``rush_rate`` exposure); its placements, upgrades, abilities and powers stay in."""
    v = rec.get("sends_attributed")
    return bool(v) if v is not None else rules_attribute_sends(rec.get("rules"))


def modified_client(rec: dict[str, Any]) -> list[int]:
    """[modified-client] The seats the replay extractor (v12, ``replay.record.modified_client``) marked as playing a
    modified client (an input the game cannot send); [] for every other record. Such a record is never pro data: the
    tables, the league pool and the simulator probe leave it out."""
    return sorted(int(s) for s in (rec.get("modified_client") or {}))


def match_signature(rec: dict[str, Any]) -> tuple:
    """What two recordings of one match share exactly: map, mode, ruleset, player names and loadouts by slot."""
    pls = sorted(rec.get("players") or [], key=lambda pl: pl.get("slot", 0))
    return (rec.get("map"), rec.get("mode"), rec.get("ruleset"), tuple(pl.get("name") for pl in pls),
            tuple(tuple(pl.get("towers") or ()) for pl in pls))


def behaviour_bag(rec: dict[str, Any]) -> Counter:
    """Timing-free multiset of a record's placements (tower, position), upgrades (tower, path, tier) and sends
    (bloonset, camo, regen), per player."""
    c: Counter = Counter()
    for a in rec.get("actions") or ():
        if a["type"] == "PlaceTower":
            c[(a["p"], "place", a.get("tower_type"), a.get("x"), a.get("y"))] += 1
        elif a["type"] == "UpgradeTower":
            c[(a["p"], "upgrade", a.get("tower_type"), a.get("path"), a.get("tier"))] += 1
    for s in rec.get("sends") or ():
        c[(s["p"], "send", s.get("bloonset"), s.get("camo"), s.get("regen"))] += 1
    return c


def bag_overlap(a: Counter, b: Counter) -> float:
    n = max(sum(a.values()), sum(b.values()))
    return sum((a & b).values()) / n if n else 1.0


def same_match(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """``a`` and ``b`` are recordings of the same match (:data:`DUP_TICK_TOL`, :data:`DUP_MIN_OVERLAP`). Only
    Battles TV records (a replay can be watched twice; a played match is recorded once) whose players all carry a
    name (the trace's ``players`` record, recorder v7) are compared: without names two matches of one map and
    loadout are too easily confused."""
    sa = match_signature(a)
    if (a.get("kind") != "battles_tv" or b.get("kind") != "battles_tv" or sa != match_signature(b) or not sa[3]
            or not all(sa[3])):
        return False
    ta, tb = a.get("ticks") or [None, None], b.get("ticks") or [None, None]
    if None in (*ta, *tb) or abs(ta[0] - tb[0]) > DUP_TICK_TOL or abs(ta[1] - tb[1]) > DUP_TICK_TOL:
        return False
    return bag_overlap(behaviour_bag(a), behaviour_bag(b)) >= DUP_MIN_OVERLAP


def duplicates(recs: Sequence[dict[str, Any]]) -> dict[str, str]:
    """``{match_id: match_id of the first recording}`` for every later recording of an already recorded match
    (order: the trace header's ``unix_time``, then match_id). The first recording is kept; the later ones stay in
    ``matches.jsonl`` but are left out of the tables."""
    out: dict[str, str] = {}
    firsts: list[dict[str, Any]] = []
    traced = [r for r in recs if r.get("kind") != REPLAY_KIND]
    for rec in sorted(traced, key=lambda r: ((r.get("source") or {}).get("unix_time") or 0, r["match_id"])):
        orig = next((f for f in firsts if same_match(f, rec)), None)
        if orig is None:
            firsts.append(rec)
        else:
            out[rec["match_id"]] = orig["match_id"]
    # [replay] a replay file of a match that was also traced: the trace record is kept (the verified one)
    for rec in sorted((r for r in recs if r.get("kind") == REPLAY_KIND), key=lambda r: r["match_id"]):
        twin = next((f for f in firsts if replay_twin(rec, f)), None)
        if twin is not None:
            out[rec["match_id"]] = twin["match_id"]
    return out


def _norm(s: Any) -> str:
    return "".join(ch for ch in str(s or "").lower() if ch.isalnum())


def named_bag(rec: dict[str, Any]) -> Counter:
    """Timing-free multiset of a record's placements (tower type), upgrades (tower type, path, tier) and sells
    (tower type), keyed by the player's normalised name instead of the slot (a replay's client order need not be
    the trace's slot order). Sends are left out: a Play With Fire trace credits every wave to both players."""
    names = {pl.get("slot"): _norm(pl.get("name")) for pl in rec.get("players") or []}
    c: Counter = Counter()
    for a in rec.get("actions") or ():
        n = names.get(a["p"])
        if a["type"] == "PlaceTower":
            c[(n, "place", a.get("tower_type"))] += 1
        elif a["type"] == "UpgradeTower":
            c[(n, "upgrade", a.get("tower_type"), a.get("path"), a.get("tier"))] += 1
        elif a["type"] == "SellTower":
            c[(n, "sell", a.get("tower_type"))] += 1
    return c


def replay_twin(replay: dict[str, Any], rec: dict[str, Any]) -> bool:
    """``replay`` (a :data:`REPLAY_KIND` record) and ``rec`` (a trace record) are the same match: the same map, the
    same two player names (normalised, in any slot order; both named) and at least :data:`DUP_MIN_OVERLAP` of the
    name-keyed placement / upgrade / sell multiset in common (:func:`named_bag`). No tick test: the replay's ticks
    are the senders' clocks, the trace's the spectator's frames."""
    if rec.get("kind") == REPLAY_KIND or _norm(replay.get("map")) != _norm(rec.get("map")) or not _norm(rec.get("map")):
        return False
    na = sorted(_norm(pl.get("name")) for pl in replay.get("players") or [])
    nb = sorted(_norm(pl.get("name")) for pl in rec.get("players") or [])
    if len(na) != 2 or na != nb or not all(na):
        return False
    return bag_overlap(named_bag(replay), named_bag(rec)) >= DUP_MIN_OVERLAP


def room_text(rec: dict[str, Any]) -> str:
    room = rec.get("room") or {}
    return f"{room.get('name') or ''} {room.get('icon') or ''}".strip()


def room_name(rec: dict[str, Any]) -> str:
    """The record's room name as the data names it (``room.name``), "" when it has none."""
    return str((rec.get("room") or {}).get("name") or "").strip()


def room_set(rooms: str | Iterable[str] | None) -> tuple[str, ...]:
    """[zomg-only] Exact room names from a comma list (``"ZOMG"``, ``"ZOMG,BFB"``) or a sequence; None -> ()."""
    if rooms is None:
        return ()
    parts = str(rooms).split(",") if isinstance(rooms, str) else [str(r) for r in rooms]
    return tuple(dict.fromkeys(p.strip() for p in parts if p.strip()))


def room_is_pro(rec: dict[str, Any], rooms: str | Iterable[str] = PRO_ROOMS_EXACT, *,
                words: str | None = None) -> bool | None:
    """[zomg-only] None when the record has no room name (unknown), else whether its room name (:func:`room_name`)
    equals one of ``rooms`` exactly (default :data:`PRO_ROOMS_EXACT`; a comma list or a sequence of names).

    ``words`` (explicit only; the harvest's legacy rule, ``bloonsim.btv.session.pro_room``): instead, None when the
    record has no room text, else whether its room name or icon holds one of the comma-separated words
    (case-insensitive); also the boss-room exclusion (:data:`BOSS_ROOM_WORDS`)."""
    if words is not None:
        low = room_text(rec).lower()
        if not low:
            return None
        return any(w.strip() and w.strip().lower() in low for w in str(words).split(","))
    name = room_name(rec)
    if not name:
        return None
    return name in room_set(rooms)


def known_rooms(recs: Sequence[dict[str, Any]], dups: dict[str, str] | None = None) -> dict[str, Any]:
    """match_id -> the room to judge it by: its own ``room``, else (a trace before recorder v8) the room of its replay
    twin (:func:`duplicates`: the replay file of a traced match carries the room in its metadata)."""
    dups = duplicates(recs) if dups is None else dups
    by_id = {r["match_id"]: r for r in recs}
    out = {r["match_id"]: r.get("room") for r in recs}
    for dup, orig in dups.items():
        if orig in by_id and dup in by_id and not room_text(by_id[orig]) and room_text(by_id[dup]):
            out[orig] = by_id[dup].get("room")
    return out


def room_counts(recs: Sequence[dict[str, Any]], pro_rooms: str | Iterable[str] = PRO_ROOMS_EXACT,
                rooms: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """``{room text or "(room unknown)": {matches, pro (True / False / None), kinds}}`` (``--check``; ``pro``:
    :func:`room_is_pro` with the exact names ``pro_rooms``); ``rooms``: :func:`known_rooms` (default: each record's
    own)."""
    out: dict[str, dict[str, Any]] = {}
    for r in recs:
        if rooms is not None:
            r = {**r, "room": rooms.get(r["match_id"])}
        k = room_text(r) or "(room unknown)"
        e = out.setdefault(k, {"matches": 0, "pro": room_is_pro(r, pro_rooms), "kinds": Counter()})
        e["matches"] += 1
        e["kinds"][r.get("kind")] += 1
    return {k: {**v, "kinds": dict(v["kinds"])} for k, v in sorted(out.items())}


def family_of(bloon: str) -> str:
    return _FAMILY_OF.get(bloon, "RBG")


def group_of(rec: dict[str, Any]) -> str:
    return f"{rec.get('mode')}/{rec.get('ruleset')}"


def round_bucket(r: int) -> str:
    for lo, hi in ROUND_BUCKETS:
        if lo <= r <= hi:
            return f"{lo}-{hi}" if hi < 999 else f"{lo}+"
    return "0"


def _bucket(x: float | None, edges: Sequence[float]) -> str:
    if x is None:
        return "?"
    for i, e in enumerate(edges):
        if x < e:
            return f"<{e:g}" if i == 0 else f"{edges[i - 1]:g}-{e:g}"
    return f">={edges[-1]:g}"


def income_bucket(x: float | None) -> str:
    return _bucket(x, INCOME_EDGES)


def cash_bucket(x: float | None) -> str:
    return _bucket(x, CASH_EDGES)


def quantiles(xs: Iterable[float], qs: Sequence[float] = QUANTILES) -> dict[str, float] | None:
    a = np.asarray(list(xs), dtype=float)
    if a.size == 0:
        return None
    out = {f"p{int(round(q * 100))}": float(np.quantile(a, q)) for q in qs}
    out["mean"] = float(a.mean())
    out["n"] = int(a.size)
    return out


def _lives_at(lives: list[list[int]], tick: int) -> int | None:
    v = None
    for t, l in lives:
        if t <= tick:
            v = l
        else:
            break
    return v


def _min_lives(lives: list[list[int]], t0: int, t1: int) -> int | None:
    v = _lives_at(lives, t0)
    for t, l in lives:
        if t0 < t <= t1:
            v = l if v is None else min(v, l)
    return v


# ------------------------------------------------------------------------------------------------------------------
# players: rank filter, weights, loadouts
Keep = dict[str, Sequence[int]]


def _player(rec: dict[str, Any], slot: int) -> dict[str, Any]:
    for pl in rec.get("players", []):
        if pl.get("slot") == slot:
            return pl
    return {}


def kept_slots(rec: dict[str, Any], rank_max: int | None) -> tuple[int, ...]:
    """The slots of ``rec`` that pass the rank filter (all when ``rank_max`` is None)."""
    if rank_max is None:
        return (0, 1)
    out = []
    for s in (0, 1):
        rk = _player(rec, s).get("rank")
        if rk is not None and int(rk) <= rank_max:
            out.append(s)
    return tuple(out)


def pro_slots(rec: dict[str, Any], rank_max: int | None = None,
              pro_rooms: str | Iterable[str] | None = PRO_ROOMS_EXACT) -> tuple[int, ...]:
    """[pro-rooms] The slots of ``rec`` that are pro data (user 2026-10-31: pro = a match in a pro arena room, not a
    leaderboard rank). With ``pro_rooms`` (exact room names, default :data:`PRO_ROOMS_EXACT`, [zomg-only]): both
    slots when :func:`room_is_pro` is True and
    the mode is not in :data:`NON_PRO_MODES`, none otherwise (a record without a room is not pro, as in the pro
    tables); ``rank_max`` additionally applies :func:`kept_slots`' rank rule. ``pro_rooms=None``: :func:`kept_slots`.
    A caller that judges a roomless trace by its replay twin passes ``{**rec, "room": known_rooms(...)[id]}``."""
    if pro_rooms is not None and (room_is_pro(rec, pro_rooms) is not True or rec.get("mode") in NON_PRO_MODES):
        return ()
    return kept_slots(rec, rank_max)


def _slots(rec: dict[str, Any], keep: Keep | None) -> Sequence[int]:
    return (0, 1) if keep is None else keep.get(rec["match_id"], ())


def weight_of(rec: dict[str, Any], slot: int) -> float:
    """The weight of a player's rows: winner / loser / no winner (:data:`WEIGHT_WINNER` etc.)."""
    w = (rec.get("result") or {}).get("winner")
    if w is None:
        return WEIGHT_UNKNOWN
    return WEIGHT_WINNER if int(w) == slot else WEIGHT_LOSER


def result_of(rec: dict[str, Any], slot: int) -> str:
    w = (rec.get("result") or {}).get("winner")
    return "unknown" if w is None else ("win" if int(w) == slot else "loss")


def loadout_of(rec: dict[str, Any], slot: int) -> tuple[list[str], str | None]:
    """(sorted loadout without the lottery tower, the lottery tower or None). The lottery tower is the player's
    ``lottery`` field, else the 4th tower when the record says ``lottery_tower``."""
    pl = _player(rec, slot)
    towers = list(pl.get("towers", []))
    lot = pl.get("lottery")
    if lot is None and rec.get("lottery_tower") and len(towers) > 3:
        lot = towers[3]
    if lot is not None and lot in towers:
        towers.remove(lot)
    return sorted(towers), lot


def loadout_key(towers: Sequence[str]) -> str:
    """The loadout key the pro lines and the loadout table share: the sorted tower names joined by ``+``."""
    return "+".join(sorted(towers))


def _last_round(rec: dict[str, Any], slot: int) -> int:
    rs = (rec.get("round_state") or {}).get(str(slot)) or {}
    if rs:
        return max(int(r) for r in rs)
    return int((rec.get("result") or {}).get("final_round") or 0)


def _player_cols(rec: dict[str, Any], slot: int) -> dict[str, Any]:
    pl = _player(rec, slot)
    lo, lot = loadout_of(rec, slot)
    return {"match_id": rec["match_id"], "map": rec["map"], "side": rec["sides"][slot], "slot": slot,
            "name": pl.get("name"), "rank": pl.get("rank"), "loadout": lo, "loadout_key": loadout_key(lo),
            "lottery": lot, "weight": weight_of(rec, slot), "result": result_of(rec, slot)}


def _is_eco_send(s: dict[str, Any]) -> bool:
    return bool(s.get("cost")) and s.get("eco") is not None and float(s["eco"]) / float(s["cost"]) >= ECO_SEND_MIN_RATIO


# ------------------------------------------------------------------------------------------------------------------
def rush_events(rec: dict[str, Any]) -> list[dict[str, Any]]:
    """Rush events of one match (see the module docstring); none when its sends are not attributed
    (:func:`sends_attributed`)."""
    out: list[dict[str, Any]] = []
    if not sends_attributed(rec):
        return out
    acts = rec["actions"]
    last_tick = rec["ticks"][1]
    for p in (0, 1):
        d = 1 - p
        sends = [s for s in rec["sends"] if s["p"] == p]
        clusters: list[list[dict[str, Any]]] = []
        for s in sends:
            if clusters and s["tick"] - clusters[-1][-1]["tick"] <= RUSH_GAP_TICKS:
                clusters[-1].append(s)
            else:
                clusters.append([s])
        boosts = [a["tick"] for a in acts if a["p"] == p and a["type"] == "ActivatePower" and a.get("category") == "Bloon"]
        lives_d = rec["lives"][str(d)]
        eco_sends = [s for s in sends if s.get("cost") and s.get("eco") is not None
                     and float(s["eco"]) / float(s["cost"]) >= ECO_SEND_MIN_RATIO]
        for c in clusters:
            cost = float(sum(s["cost"] or 0.0 for s in c))
            inc = c[0].get("income_before")
            if cost < max(RUSH_MIN_COST, RUSH_INCOME_MULT * float(inc or 0.0)):
                continue
            bank_n, bank_rate = _bank_up(eco_sends, c[0])
            by_bloon: Counter[str] = Counter()
            comp: Counter[str] = Counter()
            for s in c:
                by_bloon[s["bloon"]] += float(s["cost"] or 0.0)
                comp[s["bloonset"] + ("+C" if s["camo"] else "") + ("+R" if s["regen"] else "")] += 1
            top = by_bloon.most_common(1)[0][0]
            t0, t1 = c[0]["tick"], c[-1]["tick"]
            heads = [s["head"] for s in c if s.get("head") is not None]
            # [replay] a replay record's sends have no receiver queue (arrive / head / end None): the wave is taken
            # to spawn the tick after it was sent
            first_spawn = min(heads) if heads else (c[0]["arrive"] if c[0].get("arrive") is not None
                                                    else c[0]["tick"] + 1)
            spawn_end = max(s["end"] if s.get("end") is not None else s["tick"] + 1 for s in c)
            w1 = min(last_tick, spawn_end + RUSH_WINDOW_TICKS)
            before = _lives_at(lives_d, t0)
            after = _min_lives(lives_d, t0, w1)
            lost = (before - after) if (before is not None and after is not None) else None
            resp = [a for a in acts if a["p"] == d and first_spawn <= a["tick"] <= w1 and _defensive(a)]
            powers = [a for a in resp if a["type"] == "ActivatePower"]
            boosted = any(t0 - BOOST_WINDOW_TICKS <= b <= t1 + BOOST_WINDOW_TICKS for b in boosts)
            out.append({
                "match_id": rec["match_id"], "map": rec["map"], "sender": p, "defender": d,
                "round": c[0]["r"], "dt": c[0]["dt"], "tick": t0, "span": t1 - t0, "sends": len(c),
                "cost": cost, "eco": float(sum(s["eco"] or 0.0 for s in c)),
                "family": family_of(top), "top_bloon": top,
                "camo_frac": sum(1 for s in c if s["camo"]) / len(c),
                "regen_frac": sum(1 for s in c if s["regen"]) / len(c),
                "composition": dict(sorted(comp.items())), "boosted": boosted,
                "income_before": inc, "cash_before": c[0].get("cash_before"),
                "payouts_since_eco_send": bank_n, "bank_rate": bank_rate,
                "first_spawn": first_spawn, "spawn_end": spawn_end, "window_end": w1,
                "lives_before": before, "lives_after": after, "lives_lost": lost,
                "held": lost == 0 if lost is not None else None,
                "died": (after is not None and after <= 0),
                "reaction_delay": (resp[0]["tick"] - first_spawn) if resp else None,
                "power_delay": (powers[0]["tick"] - first_spawn) if powers else None,
                "response": [_resp_entry(a, first_spawn) for a in resp[:12]],
                "responses": len(resp),
            })
    out.sort(key=lambda e: (e["tick"], e["sender"]))
    return out


def _bank_up(eco_sends: Sequence[dict[str, Any]], first: dict[str, Any]) -> tuple[int | None, float | None]:
    """The bank-up before a rush (extracted from the match record's ``sends``: ``tick``, ``cost``, ``eco``,
    ``cash_before``, ``income_before``): ``payouts_since_eco_send`` = whole payout periods (``PAYOUT_TICKS``) between
    the sender's last eco send (:data:`ECO_SEND_MIN_RATIO`) before the rush's first send and that send (None
    without an earlier eco send), and ``bank_rate`` = the cash gained over that stretch (``cash_before`` at the rush
    minus the cash left after the eco send) over ``income_before`` x those payouts (None when a value is missing or
    no payout passed). Payout ticks are not in the record: the count is ``(t_rush - t_eco) // PAYOUT_TICKS``."""
    t0 = int(first["tick"])
    prev = [s for s in eco_sends if int(s["tick"]) < t0]
    if not prev:
        return None, None
    e = prev[-1]
    n = (t0 - int(e["tick"])) // PAYOUT_TICKS
    rate = None
    cb, ecb, inc = first.get("cash_before"), e.get("cash_before"), first.get("income_before")
    if n > 0 and cb is not None and ecb is not None and inc:
        rate = (float(cb) - (float(ecb) - float(e["cost"]))) / (float(inc) * n)
    return int(n), rate


def _defensive(a: dict[str, Any]) -> bool:
    if a["type"] not in DEFENSIVE_TYPES:
        return False
    if a["type"] == "ActivatePower":
        return a.get("category") in DEFENSIVE_POWER_CATEGORIES and not a.get("tracker_only")
    return True


def _resp_entry(a: dict[str, Any], t0: int) -> dict[str, Any]:
    e = {"dt": a["tick"] - t0, "type": a["type"]}
    for k in ("tower_type", "upgrade", "power", "mode"):
        if k in a:
            e[k] = a[k]
    return e


def baseline_gaps(rec: dict[str, Any], rushes: Sequence[dict[str, Any]]) -> dict[int, list[int]]:
    """Per player: ticks between consecutive defensive actions that both lie outside every rush window against
    that player (from round 1 on)."""
    out: dict[int, list[int]] = {0: [], 1: []}
    for p in (0, 1):
        wins = [(e["first_spawn"], e["window_end"]) for e in rushes if e["defender"] == p]
        ticks = [a["tick"] for a in rec["actions"] if a["p"] == p and a["r"] >= 1 and _defensive(a)
                 and not any(lo <= a["tick"] <= hi for lo, hi in wins)]
        out[p] = [b - a for a, b in zip(ticks, ticks[1:])]
    return out


# ------------------------------------------------------------------------------------------------------------------
def send_timing(recs: Sequence[dict[str, Any]], keep: Keep | None = None) -> dict[str, Any]:
    cells: dict[tuple[str, int], dict[str, Any]] = {}

    def cell(m: str, r: int) -> dict[str, Any]:
        return cells.setdefault((m, r), {"dts": [], "first": [], "spacing": [], "sets": Counter(), "camo": 0,
                                         "regen": 0, "boosted": 0, "n": 0, "sender_rounds": 0, "cost": []})

    for rec in recs:
        if not sends_attributed(rec):  # [pwf]
            continue
        boosts = {p: [a["tick"] for a in rec["actions"] if a["p"] == p and a["type"] == "ActivatePower"
                      and a.get("category") == "Bloon"] for p in (0, 1)}
        by: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
        for s in rec["sends"]:
            by[(s["p"], s["r"])].append(s)
        # round 0 = before round 1 starts (sends allowed from the match start; dt is negative)
        rounds = [0] + [e["round"] for e in rec["rounds"]]
        for p in _slots(rec, keep):
            for r in rounds:
                ss = by.get((p, r), [])
                for m in (rec["map"], "*"):
                    c = cell(m, r)
                    c["sender_rounds"] += 1
                    c["cost"].append(float(sum(s["cost"] or 0.0 for s in ss)))
                    if ss:
                        c["first"].append(ss[0]["dt"])
                    for i, s in enumerate(ss):
                        c["n"] += 1
                        c["dts"].append(s["dt"])
                        c["sets"][s["bloonset"]] += 1
                        c["camo"] += bool(s["camo"])
                        c["regen"] += bool(s["regen"])
                        c["boosted"] += any(abs(b - s["tick"]) <= BOOST_WINDOW_TICKS for b in boosts[p])
                        if i:
                            c["spacing"].append(s["tick"] - ss[i - 1]["tick"])
    out: dict[str, dict[str, Any]] = {}
    for (m, r), c in sorted(cells.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        n = c["n"]
        out.setdefault(m, {})[str(r)] = {
            "sends": n, "sender_rounds": c["sender_rounds"],
            "sends_per_sender_round": n / c["sender_rounds"] if c["sender_rounds"] else 0.0,
            "dt": quantiles(c["dts"]), "first_dt": quantiles(c["first"]), "spacing": quantiles(c["spacing"]),
            "cost_per_sender_round": quantiles(c["cost"]),
            "bloonsets": dict(c["sets"].most_common()),
            "camo_frac": c["camo"] / n if n else 0.0, "regen_frac": c["regen"] / n if n else 0.0,
            "boosted_frac": c["boosted"] / n if n else 0.0,
        }
    return out


def openings(recs: Sequence[dict[str, Any]], keep: Keep | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for rec in recs:
        m = out.setdefault(rec["map"], {"players": [], "keys": Counter(), "first_farm_tick": [],
                                        "farms_by_round": defaultdict(list)})
        for p in _slots(rec, keep):
            pl = [a for a in rec["actions"] if a["p"] == p and a["type"] == "PlaceTower"]
            first = pl[:OPENING_N]
            ords = {a["tower"] for a in first}
            ups = [{"tower": a["tower"], "tower_type": a.get("tower_type"), "tick": a["tick"], "r": a["r"],
                    "path": a.get("path"), "tier": a.get("tier"), "upgrade": a.get("upgrade")}
                   for a in rec["actions"] if a["p"] == p and a["type"] == "UpgradeTower" and a.get("tower") in ords
                   and a["r"] < OPENING_ROUNDS]
            key = ">".join(a["tower_type"] for a in pl[:3])
            m["keys"][key] += 1
            farms = [a for a in pl if a["tower_type"] == "BananaFarm"]
            if farms:
                m["first_farm_tick"].append(farms[0]["tick"])
            for r in range(1, OPENING_ROUNDS + 1):
                m["farms_by_round"][str(r)].append(sum(1 for a in farms if a["r"] <= r))
            m["players"].append({
                "match_id": rec["match_id"], "slot": p, "side": rec["sides"][p], "key": key,
                "placements": [{"tower": a["tower_type"], "x": a["x"], "y": a["y"], "tick": a["tick"], "r": a["r"],
                                "dt": a["dt"]} for a in first],
                "upgrades": ups,
            })
    for m in out.values():
        m["keys"] = dict(m["keys"].most_common())
        m["first_farm_tick"] = quantiles(m["first_farm_tick"])
        m["farms_by_round"] = {r: quantiles(v) for r, v in sorted(m["farms_by_round"].items(), key=lambda kv: int(kv[0]))}
    return out


def power_usage(recs: Sequence[dict[str, Any]], keep: Keep | None = None) -> dict[str, Any]:
    per: dict[str, dict[str, Any]] = {}
    cats: Counter[str] = Counter()
    for rec in recs:
        slots = _slots(rec, keep)
        for a in rec["actions"]:
            if a["type"] != "ActivatePower" or a["p"] not in slots:
                continue
            e = per.setdefault(a["power"], {"category": a.get("category", ""), "uses": [], "loadouts": 0})
            e["uses"].append({"match_id": rec["match_id"], "map": rec["map"], "p": a["p"], "r": a["r"], "dt": a["dt"],
                              "tick": a["tick"], "tracker_only": bool(a.get("tracker_only"))})
            cats[a.get("category", "")] += 1
        for pl in rec["players"]:
            if pl.get("slot") not in slots:
                continue
            for pw in pl.get("powers", []):
                per.setdefault(pw, {"category": "", "uses": [], "loadouts": 0})["loadouts"] += 1
    for name, e in per.items():
        u = e["uses"]
        e["n"] = len(u)
        e["uses_per_loadout"] = len(u) / e["loadouts"] if e["loadouts"] else None
        e["round"] = quantiles([x["r"] for x in u])
        e["dt"] = quantiles([x["dt"] for x in u])
        firsts: dict[tuple[str, int], int] = {}
        for x in u:
            k = (x["match_id"], x["p"])
            firsts[k] = min(firsts.get(k, 10**9), x["r"])
        e["first_use_round"] = quantiles(list(firsts.values()))
    return {"powers": dict(sorted(per.items())), "categories": dict(cats.most_common())}


def eco_curves(recs: Sequence[dict[str, Any]], keep: Keep | None = None) -> dict[str, Any]:
    cells: dict[tuple[str, int], dict[str, list[float]]] = {}
    for rec in recs:
        attributed = sends_attributed(rec)  # [pwf] the send columns only from attributed sends
        for p in _slots(rec, keep):
            rs = rec["round_state"][str(p)]
            for rk, st in rs.items():
                r = int(rk)
                ss = [s for s in rec["sends"] if s["p"] == p and s["r"] == r]
                for m in (rec["map"], "*"):
                    c = cells.setdefault((m, r), defaultdict(list))
                    for k in ("income", "cash", "board_spent", "lives", "farms"):
                        if st.get(k) is not None:  # [replay] board_spent is None on replay records
                            c[k].append(st[k])
                    if attributed:
                        c["sends"].append(len(ss))
                        c["eco_gained"].append(float(sum(s["eco"] or 0.0 for s in ss)))
                        c["send_cost"].append(float(sum(s["cost"] or 0.0 for s in ss)))
    out: dict[str, Any] = {}
    for (m, r), c in sorted(cells.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        out.setdefault(m, {})[str(r)] = {k: quantiles(v) for k, v in sorted(c.items())}
    return out


def farm_usage(recs: Sequence[dict[str, Any]], keep: Keep | None = None) -> dict[str, Any]:
    players = []
    for rec in recs:
        for p in _slots(rec, keep):
            acts = [a for a in rec["actions"] if a["p"] == p]
            farms = {a["tower"] for a in acts if a["type"] == "PlaceTower" and a["tower_type"] == "BananaFarm"}
            tiers: dict[int, list[int]] = {k: [0, 0] for k in farms}
            banks = 0
            for a in acts:
                if a["type"] == "UpgradeTower" and a.get("tower") in farms and a.get("tiers"):
                    tiers[a["tower"]] = a["tiers"]
                    if "Bank" in (a.get("upgrade") or "") and a.get("tier") == 3:
                        banks += 1
            first = next((a for a in acts if a["type"] == "PlaceTower" and a["tower_type"] == "BananaFarm"), None)
            cnt = rec["counts"].get(str(p), {})
            coll = {r: v.get("CollectAt", 0) + v.get("HoverCollect", 0) for r, v in cnt.items()}
            players.append({
                "match_id": rec["match_id"], "map": rec["map"], "slot": p,
                "farms": len(farms), "farm_tiers": sorted((f"{t[0]}/{t[1]}" for t in tiers.values()), reverse=True),
                "banks": banks,
                "farmers": sum(1 for a in acts if a["type"] == "PlaceTower" and a["tower_type"] == "MonkeyFarmer"),
                "farm_sells": sum(1 for a in acts if a["type"] == "SellTower" and a.get("tower") in farms),
                "first_farm": {"tick": first["tick"], "r": first["r"]} if first else None,
                "collections_per_round": quantiles(list(coll.values())),
                "withdrawals": sum(1 for a in acts if a["type"] == "WithdrawBank"),
            })
    return {"players": players,
            "farms": quantiles([x["farms"] for x in players]),
            "first_farm_round": quantiles([x["first_farm"]["r"] for x in players if x["first_farm"]]),
            "bank_users": sum(1 for x in players if x["banks"]), "players_n": len(players)}


#: the columns of one ``placements`` row (B2 ``pro-book`` builds from them)
PLACEMENT_COLUMNS = ("match_id", "map", "side", "slot", "name", "rank", "loadout", "loadout_key", "lottery", "weight",
                     "result", "tower", "ordinal", "type_ordinal", "x", "y", "tick", "r", "dt", "cash_before",
                     "income_before", "stage_tiers_by_round", "final_tiers", "sold_round", "sold_tick", "sacrificed",
                     "kept", "targeting_modes", "targeting_rounds")


def placements(recs: Sequence[dict[str, Any]], keep: Keep | None = None) -> list[dict[str, Any]]:
    """One row per ``PlaceTower`` (:data:`PLACEMENT_COLUMNS`): ``ordinal`` = the player's placement ordinal (the
    record's ``tower``), ``type_ordinal`` = 0 for the player's first tower of that type, 1 for the second, ...;
    ``stage_tiers_by_round`` = ``{round: [tier path 0, tier path 1]}`` at the end of every round from the placement
    round to the sale round (sold) or the player's last round (kept), from the upgrade history; ``final_tiers`` = the
    tiers at the sale or at the end; ``targeting_modes`` / ``targeting_rounds`` = every ``SetTargeting`` on the tower
    in order; ``weight`` = the player's (:func:`weight_of`)."""
    out: list[dict[str, Any]] = []
    for rec in recs:
        for p in _slots(rec, keep):
            cols = _player_cols(rec, p)
            last = _last_round(rec, p)
            rows: dict[int, dict[str, Any]] = {}
            ups: dict[int, list[dict[str, Any]]] = {}
            per_type: Counter[str] = Counter()
            for a in rec["actions"]:
                if a["p"] != p:
                    continue
                k = a.get("tower")
                if a["type"] == "PlaceTower":
                    t = a["tower_type"]
                    rows[k] = {**cols, "tower": t, "ordinal": k, "type_ordinal": per_type[t], "x": a["x"],
                               "y": a["y"], "tick": a["tick"], "r": a["r"], "dt": a["dt"],
                               "cash_before": a.get("cash_before"), "income_before": a.get("income_before"),
                               "sold_round": None, "sold_tick": None, "sacrificed": False,
                               "targeting_modes": [], "targeting_rounds": []}
                    per_type[t] += 1
                    ups[k] = []
                elif k not in rows:
                    continue
                elif a["type"] == "UpgradeTower" and rows[k]["sold_round"] is None and a.get("path") in (0, 1):
                    ups[k].append(a)
                elif a["type"] == "SellTower" and rows[k]["sold_round"] is None:
                    rows[k].update(sold_round=a["r"], sold_tick=a["tick"], sacrificed=bool(a.get("sacrificed")))
                elif a["type"] == "SetTargeting":
                    rows[k]["targeting_modes"].append(a.get("mode"))
                    rows[k]["targeting_rounds"].append(a["r"])
            for k in sorted(rows):
                row = rows[k]
                end = row["sold_round"] if row["sold_round"] is not None else max(last, row["r"])
                tiers = [0, 0]
                stages: dict[str, list[int]] = {}
                todo = list(ups[k])
                for r in range(row["r"], end + 1):
                    while todo and todo[0]["r"] <= r:
                        u = todo.pop(0)
                        if u.get("tiers"):
                            tiers = [int(u["tiers"][0]), int(u["tiers"][1])]
                        else:
                            tiers[int(u["path"])] += 1
                    stages[str(r)] = list(tiers)
                for u in todo:  # upgrades after the last listed round (none in a consistent record)
                    tiers = [int(u["tiers"][0]), int(u["tiers"][1])] if u.get("tiers") else tiers
                row["stage_tiers_by_round"] = stages
                row["final_tiers"] = list(tiers)
                row["kept"] = row["sold_round"] is None
                out.append({c: row[c] for c in PLACEMENT_COLUMNS})
    return out


#: the columns of one ``sequences`` row and of one of its ``steps`` (B3 ``pro-lines`` builds from them)
SEQUENCE_COLUMNS = ("match_id", "map", "side", "slot", "name", "rank", "loadout", "loadout_key", "lottery", "weight",
                    "result", "last_round", "purchase_key", "steps", "eco_sends", "sends_by_round")
STEP_COLUMNS = ("i", "kind", "key", "tick", "r", "dt", "cash_before", "income_before", "tower", "tower_type", "path",
                "tier", "upgrade", "mode", "sacrificed", "x", "y")
ECO_SEND_COLUMNS = ("tick", "r", "dt", "bloonset", "cost", "eco", "cash_before", "income_before")


def step_key(step: dict[str, Any]) -> str:
    """``T:<tower>`` (place), ``U:<ordinal>.<path>`` (upgrade), ``S:<ordinal>`` (sell), ``M:<ordinal>.<mode>``
    (target); ``?`` for an unresolved ordinal."""
    k = "?" if step.get("tower") is None else str(step["tower"])
    kind = step["kind"]
    if kind == "place":
        return f"T:{step.get('tower_type')}"
    if kind == "upgrade":
        return f"U:{k}.{step.get('path')}"
    if kind == "sell":
        return f"S:{k}"
    return f"M:{k}.{step.get('mode')}"


def sequences(recs: Sequence[dict[str, Any]], keep: Keep | None = None) -> list[dict[str, Any]]:
    """One row per player (:data:`SEQUENCE_COLUMNS`): ``steps`` = every place / upgrade / sell / target action in
    purchase order (:data:`STEP_COLUMNS`; absent fields None; ``x`` / ``y`` = a place step's recorded position on the
    row's ``side``, None on the other kinds), ``purchase_key`` = the keys of the first
    :data:`SEQUENCE_KEY_N` place / upgrade steps, ``eco_sends`` = the player's eco sends from the queue scan
    (:data:`ECO_SEND_COLUMNS`, :data:`ECO_SEND_MIN_RATIO`), ``sends_by_round`` = ``{round: {sends, cost, eco_sends,
    eco_cost, eco}}`` over all the player's sends (both None when the match's sends are not attributed,
    :func:`sends_attributed`)."""
    out: list[dict[str, Any]] = []
    for rec in recs:
        for p in _slots(rec, keep):
            steps: list[dict[str, Any]] = []
            for a in rec["actions"]:
                kind = _STEP_KINDS.get(a["type"])
                if a["p"] != p or kind is None:
                    continue
                s = {c: a.get(c) for c in STEP_COLUMNS}
                s.update(i=len(steps), kind=kind, sacrificed=bool(a.get("sacrificed")) if kind == "sell" else None)
                if kind != "place":  # the recorded spot of a PlaceTower only (on the row's ``side``)
                    s.update(x=None, y=None)
                s["key"] = step_key(s)
                steps.append(s)
            attributed = sends_attributed(rec)  # [pwf] unattributed: eco_sends / sends_by_round None
            sends = [s for s in rec["sends"] if s["p"] == p] if attributed else []
            by_round: dict[str, dict[str, Any]] = {}
            for s in sends:
                c = by_round.setdefault(str(s["r"]), {"sends": 0, "cost": 0.0, "eco_sends": 0, "eco_cost": 0.0,
                                                      "eco": 0.0})
                c["sends"] += 1
                c["cost"] += float(s.get("cost") or 0.0)
                c["eco"] += float(s.get("eco") or 0.0)
                if _is_eco_send(s):
                    c["eco_sends"] += 1
                    c["eco_cost"] += float(s["cost"])
            out.append({**_player_cols(rec, p), "last_round": _last_round(rec, p),
                        "purchase_key": [s["key"] for s in steps if s["kind"] in ("place", "upgrade")][:SEQUENCE_KEY_N],
                        "steps": steps,
                        "eco_sends": ([{c: s.get(c) for c in ECO_SEND_COLUMNS} for s in sends if _is_eco_send(s)]
                                      if attributed else None),
                        "sends_by_round": (dict(sorted(by_round.items(), key=lambda kv: int(kv[0])))
                                           if attributed else None)})
    return out


def placement_summary(rows: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """``{"<map>/<side>/<tower>": {n, kept, weight, matches}}`` (``--check``)."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        c = out.setdefault(f"{r['map']}/{r['side']}/{r['tower']}", {"n": 0, "kept": 0, "weight": 0.0, "matches": set()})
        c["n"] += 1
        c["kept"] += bool(r["kept"])
        c["weight"] += float(r["weight"])
        c["matches"].add(r["match_id"])
    return {k: {**v, "matches": len(v["matches"])} for k, v in sorted(out.items())}


def sequence_summary(rows: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """``{"<loadout key>": {players, weight, maps}}`` (``--check``)."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        c = out.setdefault(r["loadout_key"], {"players": 0, "weight": 0.0, "maps": Counter()})
        c["players"] += 1
        c["weight"] += float(r["weight"])
        c["maps"][r["map"]] += 1
    return {k: {**v, "maps": dict(sorted(v["maps"].items()))} for k, v in sorted(out.items())}


# ------------------------------------------------------------------------------------------------------------------
def build_tables(recs: Sequence[dict[str, Any]], rank_max: int | None = None,
                 pro_rooms: str | Iterable[str] | None = None) -> dict[str, Any]:
    """Every table, per ``mode/ruleset`` group, human matches only; with ``rank_max`` only the players ranked at
    most ``rank_max`` (module docstring, "Player filter"); with ``pro_rooms`` (exact room names, a comma list or a
    sequence: [zomg-only] :data:`PRO_ROOMS`) only the
    matches whose room is a known pro room (:func:`room_is_pro`; a trace without a room is judged by its replay
    twin's room, :func:`known_rooms`; unknown rooms are excluded too; the excluded ones are listed under
    ``room_excluded``). Later recordings of one match and replay files of a traced match (:func:`duplicates`) are
    left out and listed under ``duplicates``."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    keep: Keep = {}
    if pro_rooms is not None:
        pro_rooms = ",".join(room_set(pro_rooms)) or None  # the tables' ``pro_rooms`` field: the comma list
    dups = duplicates(recs)
    rooms = known_rooms(recs, dups)
    excluded: list[str] = []
    modified: list[str] = []
    for rec in recs:
        if rec.get("kind") not in HUMAN_KINDS or rec["match_id"] in dups:
            continue
        if modified_client(rec):  # [modified-client] never pro (or human-table) data
            modified.append(rec["match_id"])
            continue
        # [pro-rooms] pro only by construction (user, 2026-10-29): a match whose room is unknown (traces before
        # recorder v8 without a replay twin) is left out of the pro tables too, not only a known non-pro room
        if pro_rooms is not None and (room_is_pro({"room": rooms.get(rec["match_id"])}, pro_rooms) is not True
                                      or rec.get("mode") in NON_PRO_MODES):
            # [pro-modes] the ladder is Battle Arena play: a Card Battle / Defense match in a "Ceramic" room
            # (CardBattle_Ceramic, 2026-10-29 harvest) is another game and never pro data
            excluded.append(rec["match_id"])
            continue
        slots = kept_slots(rec, rank_max)
        if slots:
            keep[rec["match_id"]] = slots
            groups[group_of(rec)].append(rec)
    out: dict[str, Any] = {"version": TABLES_VERSION, "params": params(), "rank_max": rank_max,
                           "pro_rooms": pro_rooms, "room_excluded": sorted(excluded),
                           "modified_client": sorted(modified),
                           "duplicates": dict(sorted(dups.items())), "groups": {}}
    for g, rs in sorted(groups.items()):
        rs = sorted(rs, key=lambda r: r["match_id"])
        every = [e for rec in rs for e in rush_events(rec)]
        rushes = [e for e in every if e["sender"] in keep[e["match_id"]]]
        defended = [e for e in every if e["defender"] in keep[e["match_id"]]]
        base: list[int] = []
        for rec in rs:
            if not sends_attributed(rec):  # [pwf] its rush windows are unknown
                continue
            bg = baseline_gaps(rec, [e for e in every if e["match_id"] == rec["match_id"]])
            for p in keep[rec["match_id"]]:
                base += bg[p]
        delays = [e["reaction_delay"] for e in defended if e["reaction_delay"] is not None]
        pdelays = [e["power_delay"] for e in defended if e["power_delay"] is not None]
        out["groups"][g] = {
            "matches": [r["match_id"] for r in rs],
            "sends_unattributed": [r["match_id"] for r in rs if not sends_attributed(r)],
            "slots": {r["match_id"]: list(keep[r["match_id"]]) for r in rs},
            "send_timing": send_timing(rs, keep),
            "rushes": rushes,
            "reaction": {"delay": quantiles(delays), "power_delay": quantiles(pdelays),
                         "baseline_gap": quantiles(base),
                         "no_response": sum(1 for e in defended if e["reaction_delay"] is None),
                         "samples": sorted(delays)},
            "openings": openings(rs, keep),
            "powers": power_usage(rs, keep),
            "eco": eco_curves(rs, keep),
            "farms": farm_usage(rs, keep),
            "placements": placements(rs, keep),
            "sequences": sequences(rs, keep),
        }
    return out


def params() -> dict[str, Any]:
    return {"rush_gap_ticks": RUSH_GAP_TICKS, "rush_min_cost": RUSH_MIN_COST, "rush_income_mult": RUSH_INCOME_MULT,
            "rush_window_ticks": RUSH_WINDOW_TICKS, "boost_window_ticks": BOOST_WINDOW_TICKS,
            "eco_send_min_ratio": ECO_SEND_MIN_RATIO, "payout_ticks": PAYOUT_TICKS,
            "opening_n": OPENING_N, "opening_rounds": OPENING_ROUNDS, "families": list(FAMILIES),
            "round_buckets": [round_bucket(lo) for lo, _ in ROUND_BUCKETS], "income_edges": list(INCOME_EDGES),
            "cash_edges": list(CASH_EDGES), "defensive_types": list(DEFENSIVE_TYPES),
            "defensive_power_categories": list(DEFENSIVE_POWER_CATEGORIES),
            "weights": {"winner": WEIGHT_WINNER, "loser": WEIGHT_LOSER, "unknown": WEIGHT_UNKNOWN},
            "sequence_key_n": SEQUENCE_KEY_N}


# ------------------------------------------------------------------------------------------------------------------
# priors
def build_priors(recs: Sequence[dict[str, Any]], tables: dict[str, Any]) -> dict[str, Any]:
    """Opponent priors per group (see the module docstring)."""
    out: dict[str, Any] = {"version": TABLES_VERSION, "params": params(), "rank_max": tables.get("rank_max"),
                           "groups": {}}
    for g, tg in tables["groups"].items():
        rs = [r for r in recs if r["match_id"] in set(tg["matches"])]
        rushes = tg["rushes"]
        # exposure: every (match, sender, round) with the sender's income / cash at its round start
        cells: dict[str, dict[str, Any]] = {}

        def bump(key: str, fam: str | None) -> None:
            c = cells.setdefault(key, {"exposure": 0, "rushes": {}})
            if fam is None:
                c["exposure"] += 1
            else:
                c["rushes"][fam] = c["rushes"].get(fam, 0) + 1

        # one outcome per sender-round: the family of its costliest rush, or none
        top: dict[tuple[str, int, int], dict[str, Any]] = {}
        for e in rushes:
            k3 = (e["match_id"], e["sender"], e["round"])
            if k3 not in top or e["cost"] > top[k3]["cost"]:
                top[k3] = e
        slots = tg.get("slots") or {}
        for rec in rs:
            if not sends_attributed(rec):  # [pwf] no rush outcome is known for its sender-rounds
                continue
            for p in slots.get(rec["match_id"], (0, 1)):
                for rk, st in rec["round_state"][str(p)].items():
                    r = int(rk)
                    e = top.get((rec["match_id"], p, r))
                    for k in _rate_keys(r, st.get("income"), st.get("cash")):
                        bump(k, None)
                        if e is not None:
                            bump(k, e["family"])
        delays = tg["reaction"]["samples"]
        size_inc = [e["cost"] / e["income_before"] for e in rushes if e.get("income_before")]
        size_cash = [e["cost"] / e["cash_before"] for e in rushes if e.get("cash_before")]
        # what the sender HAD at the rush (the cash model's rush_income_mult) and the bank-up before it (bank_k,
        # bank_frac); rushes from tables built before these columns simply lack them
        had = [e["cash_before"] / e["income_before"] for e in rushes
               if e.get("cash_before") is not None and e.get("income_before")]
        bank_n = [e["payouts_since_eco_send"] for e in rushes if e.get("payouts_since_eco_send") is not None]
        bank_r = [e["bank_rate"] for e in rushes if e.get("bank_rate") is not None]
        open_c: dict[str, Any] = {}
        for m, o in tg["openings"].items():
            tot = sum(o["keys"].values())
            k = len(o["keys"]) + 1
            open_c[m] = {"n": tot, "freq": {key: (n + 0.5) / (tot + 0.5 * k) for key, n in o["keys"].items()},
                         "unseen": 0.5 / (tot + 0.5 * k)}
        out["groups"][g] = {
            "matches": len(rs),
            "rush_rate": dict(sorted(cells.items())),
            "rush_size": {"cost_over_income": quantiles(size_inc), "cost_over_cash": quantiles(size_cash),
                          "cash_over_income": quantiles(had), "bank_payouts": quantiles(bank_n),
                          "bank_rate": quantiles(bank_r)},
            "reaction_delay": {"quantiles": quantiles(delays), "lognormal": _lognormal(delays),
                               "power": tg["reaction"]["power_delay"], "baseline_gap": tg["reaction"]["baseline_gap"],
                               "no_response": tg["reaction"]["no_response"], "samples": delays},
            "opening_clusters": open_c,
            "held": {"rushes": len(rushes), "held": sum(1 for e in rushes if e["held"]),
                     "died": sum(1 for e in rushes if e["died"])},
        }
    return out


def _rate_keys(r: int, income: float | None, cash: float | None) -> list[str]:
    rb = round_bucket(r)
    ib, cb = income_bucket(income), cash_bucket(cash)
    return [f"r={r}", f"rb={rb}", f"rb={rb}|inc={ib}", f"rb={rb}|inc={ib}|cash={cb}", "all"]


def _lognormal(xs: Sequence[float]) -> dict[str, float] | None:
    a = np.asarray([x for x in xs if x > 0], dtype=float)
    if a.size < 2:
        return None
    lg = np.log(a)
    return {"mu": float(lg.mean()), "sigma": float(lg.std(ddof=1)), "n": int(a.size), "unit": "ticks"}


class OpponentPriors:
    """Read side of ``priors.json`` for one group (default ``Arena/Default``; an Assault group once recorded).

    >>> pri = OpponentPriors.load(path)
    >>> pri.p_rush(13, income=550, cash=2000)      # {"none": 0.71, "BWZ": 0.08, ...}
    >>> pri.reaction_delay(0.5)                     # median ticks from first rush spawn to the first defensive action
    """

    def __init__(self, data: dict[str, Any], group: str) -> None:
        self.group = group
        self.data = data
        self.families = list(data.get("params", {}).get("families", FAMILIES))

    @classmethod
    def load(cls, path: str | Path, group: str = "Arena/Default") -> "OpponentPriors":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        if group not in d["groups"]:
            raise KeyError(f"no priors for group {group!r} (have {sorted(d['groups'])})")
        return cls(d["groups"][group], group)

    def p_rush(self, round_: int, income: float | None = None, cash: float | None = None, *,
               alpha: float = 0.5, min_exposure: int = 4) -> dict[str, float]:
        """P(no rush / a rush of each family starts in round ``round_`` of one sender), from the most specific
        cell with at least ``min_exposure`` sender-rounds (round bucket x income x cash, then round bucket x income,
        round bucket, the exact round, all rounds), additive smoothing ``alpha`` per outcome."""
        rate = self.data["rush_rate"]
        rb = round_bucket(round_)
        cands = []
        if income is not None and cash is not None:
            cands.append(f"rb={rb}|inc={income_bucket(income)}|cash={cash_bucket(cash)}")
        if income is not None:
            cands.append(f"rb={rb}|inc={income_bucket(income)}")
        cands += [f"rb={rb}", f"r={round_}", "all"]
        cell = None
        for k in cands:
            c = rate.get(k)
            if c is not None and c["exposure"] >= min_exposure:
                cell = c
                break
        if cell is None:
            cell = rate.get("all", {"exposure": 0, "rushes": {}})
        n = cell["exposure"]
        fam = {f: cell["rushes"].get(f, 0) for f in self.families}
        none = max(0, n - sum(fam.values()))
        k = len(self.families) + 1
        tot = n + alpha * k
        out = {"none": (none + alpha) / tot}
        out.update({f: (v + alpha) / tot for f, v in fam.items()})
        return out

    def reaction_delay(self, q: float) -> float | None:
        """Quantile ``q`` of the reaction delay in ticks (empirical; None without samples)."""
        s = self.data["reaction_delay"]["samples"]
        if not s:
            return None
        return float(np.quantile(np.asarray(s, dtype=float), q))

    def sample_reaction_delay(self, rng: Generator) -> float | None:
        ln = self.data["reaction_delay"]["lognormal"]
        if ln is None:
            return self.reaction_delay(float(rng.random()))
        return float(math.exp(rng.normal(ln["mu"], ln["sigma"])))

    def opening_frequencies(self, map_name: str) -> dict[str, float]:
        return dict(self.data["opening_clusters"].get(map_name, {}).get("freq", {}))


# ------------------------------------------------------------------------------------------------------------------
def coverage(recs: Sequence[dict[str, Any]], tables: dict[str, Any]) -> dict[str, Any]:
    """What the dataset covers: matches per group / map / kind, rounds per map, rush events, reaction samples,
    and the competitive maps with no match yet."""
    by_map: dict[str, dict[str, Any]] = {}
    for rec in recs:
        m = by_map.setdefault(rec["map"], {"matches": 0, "max_round": 0, "groups": Counter(), "kinds": Counter()})
        m["matches"] += 1
        m["max_round"] = max(m["max_round"], rec["result"]["final_round"])
        m["groups"][group_of(rec)] += 1
        m["kinds"][rec["kind"]] += 1
    for m in by_map.values():
        m["groups"], m["kinds"] = dict(m["groups"]), dict(m["kinds"])
    groups = {}
    for g, tg in tables["groups"].items():
        rushes = tg["rushes"]
        groups[g] = {"matches": len(tg["matches"]), "rush_events": len(rushes),
                     "rush_families": dict(Counter(e["family"] for e in rushes).most_common()),
                     "rush_rounds": dict(sorted(Counter(e["round"] for e in rushes).items())),
                     "reaction_samples": len(tg["reaction"]["samples"]),
                     "sender_rounds": sum(c["sender_rounds"] for r, c in tg["send_timing"].get("*", {}).items()),
                     "placements": len(tg.get("placements", [])), "sequences": len(tg.get("sequences", []))}
    ranks = [(r["match_id"], _player(r, s).get("rank")) for r in recs for s in (0, 1)]
    ranked = [(m, rk) for m, rk in ranks if rk is not None]
    pro = [m for m, rk in ranked if int(rk) <= PRO_RANK_MAX]
    return {"matches": len(recs), "maps": dict(sorted(by_map.items())), "groups": groups,
            "missing_maps": [m for m in COVERAGE_MAPS if m not in by_map],
            "assault_matches": sum(1 for r in recs if r.get("mode") == "Assault"),
            "ranked_matches": len({m for m, _ in ranked}), "unranked_matches": len(recs) - len({m for m, _ in ranked}),
            "ranked_players": len(ranked), "pro_players": len(pro),
            "duplicates": dict(tables.get("duplicates") or {}),
            "attribution":dict(Counter((r.get("attribution") or {}).get("status", "none") for r in recs).most_common())}


# ------------------------------------------------------------------------------------------------------------------
# [pro-priors] the leave-one-match-out fit (docs/data/PRO_DATA_TO_DEFAULTS.md section 4.2)
def loo_fit(recs: Sequence[dict[str, Any]], group: str | None = None, *, base: Any = None, fit: Any = None,
            priors_of: Any = None, tables_kw: dict[str, Any] | None = None) -> dict[str, Any]:
    """Leave-one-match-out fit of the opponent cash model (DESIGN §9.4; ``opponent.cash_model.FITTED``).

    For each human match ``m`` of ``group`` (sorted by ``match_id``): the priors of every other match of the group
    (``priors_of(train) -> group dict | None``; default :func:`build_tables` (with ``tables_kw``) then
    :func:`build_priors`, that group's entry), the model fitted on them (``fit(group_dict, base) -> model``; default
    ``OpponentCashModel.from_priors``; a fold without training priors keeps ``base``), and ``m``'s rushes
    (:func:`rush_events`) scored against it:

    * **covered**: ``cash_before <= rush_income_mult x income_before x (1 + slack_frac)`` (``rush_income_mult``
      None: covered); rushes without ``cash_before`` / a positive ``income_before`` are not scored;
    * **bank predicted**: ``payouts_since_eco_send >= bank_k`` implies ``bank_rate >= 0.5 x bank_frac``; scored for
      rushes with both bank-up columns.

    ``group`` None: the first ``Assault/*`` group of the human matches, else the first (the ``bounds fit`` rule).
    Returns ``{"group", "matches", "rushes" (scored), "covered", "coverage" (pooled over folds; None without a scored
    rush), "bank_scored", "bank_predicted", "bank_prediction", "slack_frac", "fit" (the parameters fitted on every
    match of the group), "spread" ({param: (max - min) / |median| over the folds that had training priors; None
    with fewer than two such folds or a zero median}), "folds" (per held-out match: its parameters, training rushes,
    scored / covered counts)}``. Deterministic: no RNG, fold order by match id."""
    params_ = ("rush_income_mult", "bank_k", "bank_k_full", "bank_frac")  # opponent.cash_model.FITTED
    if base is None or fit is None:
        from bloonsim.opponent.cash_model import OpponentCashModel

        if base is None:
            base = OpponentCashModel.preset("lenient")
        if fit is None:
            def fit(gp: dict[str, Any], b: Any) -> Any:
                return OpponentCashModel.from_priors(OpponentPriors(gp, str(group)), b)
    dups = duplicates(recs)  # [dedupe] a held-out match's second recording must not train its fold
    human = [r for r in recs if r.get("kind") in HUMAN_KINDS and r["match_id"] not in dups]
    if group is None:
        names = sorted({group_of(r) for r in human})
        group = next((g for g in names if g.startswith("Assault")), names[0] if names else None)
    rs = sorted((r for r in human if group_of(r) == group), key=lambda r: r["match_id"])
    if priors_of is None:
        def priors_of(train: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
            if not train:
                return None
            t = build_tables(train, **(tables_kw or {}))
            return build_priors(train, t)["groups"].get(group)

    def values(m: Any) -> dict[str, float | None]:
        return {k: (None if getattr(m, k) is None else float(getattr(m, k))) for k in params_}

    def train_n(gp: dict[str, Any] | None) -> int:
        q = ((gp or {}).get("rush_size") or {}).get("cash_over_income") or {}
        return int(q.get("n", 0) or 0)

    folds: list[dict[str, Any]] = []
    tot = cov = bank_n = bank_ok = 0
    slack = float(getattr(base, "slack_frac", 0.0))
    for m in rs:
        gp = priors_of([r for r in rs if r["match_id"] != m["match_id"]])
        model = fit(gp, base) if gp else base
        mult = getattr(model, "rush_income_mult", None)
        bank_k, bank_frac = float(model.bank_k), float(model.bank_frac)
        slack = float(getattr(model, "slack_frac", slack))
        n = c = bn = bk = 0
        for e in rush_events(m):
            cb, inc = e.get("cash_before"), e.get("income_before")
            if cb is not None and inc:
                n += 1
                c += mult is None or float(cb) <= float(mult) * float(inc) * (1.0 + slack)
            pn, rate = e.get("payouts_since_eco_send"), e.get("bank_rate")
            if pn is not None and rate is not None:
                bn += 1
                bk += float(pn) < bank_k or float(rate) >= 0.5 * bank_frac
        tot, cov, bank_n, bank_ok = tot + n, cov + c, bank_n + bn, bank_ok + bk
        folds.append({"match_id": m["match_id"], "params": values(model), "trained": bool(gp),
                      "train_rushes": train_n(gp), "rushes": n, "covered": c,
                      "coverage": (c / n) if n else None, "bank_scored": bn, "bank_predicted": bk})
    spread: dict[str, float | None] = {}
    for k in params_:
        xs = [f["params"][k] for f in folds if f["trained"] and f["params"][k] is not None]
        med = float(np.median(xs)) if xs else 0.0
        spread[k] = (max(xs) - min(xs)) / abs(med) if len(xs) >= 2 and med != 0.0 else None
    gp_all = priors_of(rs)
    full = fit(gp_all, base) if gp_all else base
    return {"group": group, "matches": len(rs), "rushes": tot, "covered": cov,
            "coverage": (cov / tot) if tot else None, "bank_scored": bank_n, "bank_predicted": bank_ok,
            "bank_prediction": (bank_ok / bank_n) if bank_n else None, "slack_frac": slack,
            "fit": values(full), "fit_rushes": train_n(gp_all), "spread": spread, "folds": folds}
