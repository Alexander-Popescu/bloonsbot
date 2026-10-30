"""A Battles TV replay file -> a real-match dataset record (the schema of :mod:`bloonsim.trace.dataset`).

User decision 2026-10-29: the replay files the recorder dylib captures (``game_data/traces/replays/<id>.btdbreplay``
+ ``.meta.json``, ``docs/live/REPLAY_DUMP_2026-10-29.md``) are the dataset source (seconds per card instead of a
match-length playback); the trace recorder is the validation tool. :func:`extract` builds one record (and a
timed-inputs file) from a parsed replay, :func:`ingest` stores it with :func:`bloonsim.trace.dataset.store`.

What a replay gives (both players' own message streams, ``bloonsim.replay.mapping``) and how it fills the record:

* ``kind`` ``"battles_tv_replay"``; ``match_id`` = the replay id (the meta's ``match_id``, else the file stem);
  ``map`` from the stream (``ChangeMap``) or the meta; ``players`` from the loadouts (event 60) and the names
  (``SendingPlayerInfo`` / the meta; no rank); slot = client, ``sides`` ``["left", "right"]`` (the two cross-checked
  matches pair client c with trace slot c; not checked against the map); ``room`` = the meta's ``{name, crc, icon}``.
* ``mode`` from the room (:func:`mode_of_room`), ``ruleset`` inferred (:func:`infer_ruleset`): the replay carries
  no rule names, so each rule file that changes something observable is tested on the stream.
* ``ticks``: the sender's match clock (``tick_base`` net_tick: each client's GT net ticks), 60 per second; the two
  players' clocks agree within a few ticks. ``tick_offset`` 0, ``recorded_every`` None (no frames).
* ``rounds``: round r starts at the host's first ``HostStartingARound`` for round r + 1 (the host schedules the next
  round when one starts: DUAHLFW 360 / 912 / 1458 / 2038 vs the trace's 360 / 911 / 1458 / 2040); the last round
  from the GT round field. Both players get the same start tick.
* ``actions``: PlaceTower, UpgradeTower (tier, tiers, upgrade name), SellTower, SetTargeting, UseAbility (``slot`` =
  the message's ability index; an Overclock pick with ``target_tower``), TowerCommand (the aircraft commands on the
  placed tower with the sim's names: flight_mode, move_target, patrol; redeploy and switch_hand as the replay names
  them, unsupported by the sim), SendBloons (bloon, count, cost, eco from the send definition), ActivatePower (power,
  category, x, y). Tower references are placement ordinals per player, as in the trace records. SetAimPoint is
  counted per round (``counts``), and so are the collected collectables (``CollectAt``: ids in event 31).
* ``host_schedule``: every ``HostStartingARound`` [tick, round, client] (the mirror inputs of :func:`mirror_inputs`).
* ``sends``: one row per SendBloons message (the sender's own stream: exact sender, tick and wave id; no queue).
* ``lives``: per slot [[tick, lives]] from event 9 (the sender reports its own lives at each change), starting
  from the ruleset's starting lives at tick 0; ``series``: per slot [tick, cash, income, lives] at each GT net tick
  (the sender's own ledger, about every 2 s); ``round_state``: the latest GT at or before each round start (cash,
  income), lives, towers and farms standing.
* ``result``: winner from the relay's PD messages (``bloonsim.replay.parser`` [pd-winner]), ``ended`` "lives" /
  "surrender" / "disconnect" / "replay_end", final lives (event 9, else the starting lives), final round.

Left null (:data:`NULL_FIELDS`, not in a replay): ``actions[].cash_before`` / ``income_before`` (the GT samples are
up to ~2 s old: a purchase in between would be missed, so they are not used as "cash before"), ``sends[].arrive`` /
``head`` / ``end`` / ``queue_pos`` / ``interval`` / ``cash_before`` (no receiver queue), ``round_state[].board_spent``,
``players[].rank`` / ``rank_date`` / ``rank_board``, ``attribution`` (no picker entry), ``spectating`` /
``local_slot`` (no recording client), ``derive_notes`` hold the inference notes instead, SellTower ``sacrificed``.
"""

from __future__ import annotations

import bisect
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

from bloonsim.match import actions as A
from bloonsim.replay import format as F
from bloonsim.replay.mapping import remap_tower_ids
from bloonsim.replay.parser import ParsedReplay, load_replay, sidecar_path

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData

KIND = "battles_tv_replay"
#: bump when the replay extraction changes what a record contains (manifest ``extractor_version`` of replay entries).
#: 2 (2026-10-30, replay-fidelity): aircraft commands on the placed tower with the sim's command names
#: (``mapping`` [air-ref] / [air-cmd]), Overclock picks as ``UseAbility(target_tower_id)`` ([overclock]),
#: ``host_schedule`` ([resync])
REPLAY_EXTRACTOR_VERSION = 2
SOURCE_KIND = "replay"
NULL_FIELDS = ("actions[].cash_before", "actions[].income_before", "sends[].arrive", "sends[].head", "sends[].end",
               "sends[].queue_pos", "sends[].interval", "sends[].cash_before", "sends[].income_before",
               "round_state[].board_spent", "players[].rank", "players[].rank_date", "players[].rank_board",
               "attribution (status no_entry)", "spectating", "local_slot", "recorded_every", "SellTower.sacrificed",
               "rules (no rule names in a replay: ruleset_inference instead)")
FARM_TOWERS = ("BananaFarm",)
#: the boost events (no power name on the wire) -> the loadout power family they use
BOOST_EVENT_PREFIX = {int(F.EventType.OpponentActivatedTowerBoost): "TowerPower_",
                      int(F.EventType.OpponentActivatedBloonBoost): "BloonPower_"}

# ------------------------------------------------------------------------------------------------------------------
# mode and ruleset


def mode_of_room(room: dict[str, Any] | None) -> tuple[str | None, str]:
    """(mode, how) from the meta's arena room. Rooms seen 2026-10-29 (``room_name`` / ``room_icon``):
    ``Assault`` / ``Assault_Custom_Club`` (a private Assault match) -> Assault; ``Defense`` -> Defense;
    ``CardBattle_Yellow_Club`` (icon rules_yellow) -> CardBattle; the arena rooms ``White``, ``Lead_Club``,
    ``Ceramic_Club``, ``MOAB_Club``, ``BFB`` (icons rules_white / lead / ceramic / moab / bfb), and every other
    non-empty room -> Arena. No room -> None."""
    name = str((room or {}).get("name") or "")
    low = (name + " " + str((room or {}).get("icon") or "")).lower()
    if not low.strip():
        return None, "no room in the replay's metadata"
    for word, mode in (("cardbattle", "CardBattle"), ("assault", "Assault"), ("defense", "Defense")):
        if word in low.replace("_", ""):
            return mode, f"room {name!r} names {mode}"
    return "Arena", f"room {name!r}: an arena room"


#: the round-2 schedule the host sends at the start of round 1 (``HostStartingARound.host_time``, s): 28.66 in every
#: normal-speed dump, 22.7 under ``Modes/Speed`` (GiveCashTimer 4.2, BloonSpawnTimeMul 0.47): the midpoint decides
SPEED_HOST_TIME_SPLIT = 25.7
#: ``Modes/MegaBoosts`` / ``Modes/BoostsOnly`` force these powers on both players (LobbyRules.ForcedPowers)
MEGA_POWERS = frozenset({"TowerPower_MegaBoost", "BloonPower_MegaBoost"})
BOOST_POWERS = frozenset({"TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes"})
#: eco per send relative to the send definitions' IncomeChange, measured on the sender's GT income across GT
#: intervals that hold sends (income below this, under the eco cap): 1 normal, 2 with one doubling rule
#: (Bananza or PlayWithFire: BloonSpawnIncomeMul 2), 4 with both (the multipliers stack: DUDHBRS 3.95, DUSMGEG 4-5)
ECO_INCOME_CAP = 1500.0
ECO_MIN_INTERVALS = 3


def _first_gt(rep: ParsedReplay, client: int) -> F.NetTick | None:
    nts = rep.net_ticks(client)
    return nts[0].net_tick if nts else None


def eco_ratio(rep: ParsedReplay, gd: "GameData") -> tuple[float | None, int]:
    """(measured income gained / the sends' IncomeChange, GT intervals used) over both players."""
    defs = {s.name: s for s in gd.sends}
    got = exp = 0.0
    n = 0
    per = rep.per_player()
    for c in (0, 1):
        gts = [(m.time, m.net_tick.income) for m in rep.net_ticks(c) if m.net_tick and m.net_tick.income is not None]
        sends = [a for a in per.get(c, []) if isinstance(a.action, A.SendBloons)]
        times = [a.time for a in sends]
        for (t0, i0), (t1, i1) in zip(gts, gts[1:]):
            if i0 > ECO_INCOME_CAP or i1 > ECO_INCOME_CAP:
                continue
            lo, hi = bisect.bisect_right(times, t0), bisect.bisect_right(times, t1)
            e = sum(defs[a.action.bloonset].income_change for a in sends[lo:hi] if a.action.bloonset in defs)
            if e > 0:
                exp += e
                got += i1 - i0
                n += 1
    return (got / exp if exp and n >= ECO_MIN_INTERVALS else None), n


def infer_ruleset(rep: ParsedReplay, mode: str | None, gd: "GameData", root: Any = None) -> dict[str, Any]:
    """The ruleset of a replay from what each rule file changes in the stream (no rule names are recorded):

    * ``Bananza`` (MoneyModifier 2): both players' first GT shows at least 1.5 x the mode's starting income (500
      instead of 250; the starting cash doubles too, 1300, but may be spent before the first GT);
    * ``Speed``: the round-2 schedule sent at the start of round 1 is 22.7 s instead of 28.66 s
      (:data:`SPEED_HOST_TIME_SPLIT`);
    * ``PlayWithFire`` (BloonSpawnIncomeMul 2, sends also go to the sender): the eco per send is twice what the
      Bananza flag explains (:func:`eco_ratio`); untestable (taken as absent) without enough eco sends;
    * ``MegaBoosts`` / ``BoostsOnly``: both loadouts hold the forced powers (:data:`MEGA_POWERS` / :data:`BOOST_POWERS`
      exactly); ``RandomTrio``: both players have the same three towers and the same powers (ForceRandomiseTowersSame);
    * CardBattle mode: the ``CardBattle`` ruleset.

    The ruleset is the one of ``RuleSets/*.ruleset`` whose rule list (FreePowerups and Bananza_WithFire aside) is
    that set (the shortest name on a tie, ``trace.setup``'s rule); ``Default`` for the empty set. Not testable here:
    SuddenDeath, Tournament, the map-pool rules. Returns {ruleset, flags, candidates, notes}."""
    from bloonsim.data import jsonc
    from bloonsim.data.locate import find_game_data_root

    notes: list[str] = []
    flags: dict[str, bool | None] = {}
    if mode == "CardBattle":
        return {"ruleset": "CardBattle", "flags": {}, "candidates": ["CardBattle"],
                "notes": ["CardBattle mode: the CardBattle ruleset"]}
    from bloonsim.data.gamedata import load_game_data

    g = [_first_gt(rep, c) for c in (0, 1)]
    try:  # the mode's own starting income (Defense 75, the others 250)
        base_income = float(load_game_data(root, mode or "Arena", "Default").rules.give_cash_amount) or 250.0
    except Exception:
        base_income = 250.0
    # the first GT's income (cash may already be spent: DUAHLFW client 1 placed a $1100 farm before its first GT)
    flags["Bananza"] = bool(g[0] and g[1] and g[0].income is not None and g[1].income is not None
                            and min(g[0].income, g[1].income) >= 1.5 * base_income)
    if flags["Bananza"]:
        notes.append(f"starting income {g[0].income:g} / {g[1].income:g} = 2 x {base_income:g}: Bananza")
    hs = rep.events(F.EventType.HostStartingARound)
    if hs and hs[0].event is not None:
        flags["Speed"] = float(hs[0].event.fields["host_time"]) < SPEED_HOST_TIME_SPLIT
    else:
        flags["Speed"] = None
        notes.append("no HostStartingARound: Speed untested (taken as absent)")
    ratio, n = eco_ratio(rep, gd)
    if ratio is None:
        flags["PlayWithFire"] = None
        notes.append(f"eco per send not measurable ({n} GT intervals with eco sends): PlayWithFire untested "
                     "(taken as absent)")
    else:
        flags["PlayWithFire"] = ratio / (2.0 if flags["Bananza"] else 1.0) >= 1.5
        notes.append(f"eco per send x{ratio:.2f} of the definitions over {n} GT intervals")
    pw = [set(p.powers) for p in rep.metadata.players[:2]]
    tw = [list(p.towers) for p in rep.metadata.players[:2]]
    flags["MegaBoosts"] = bool(pw and all(MEGA_POWERS <= s for s in pw))
    flags["BoostsOnly"] = bool(pw and all(s == BOOST_POWERS for s in pw))
    flags["RandomTrio"] = bool(len(tw) == 2 and len(tw[0]) == 3 and sorted(tw[0]) == sorted(tw[1])
                               and pw[0] == pw[1] and not flags["BoostsOnly"] and not flags["MegaBoosts"])
    want = {k for k, v in flags.items() if v}
    try:
        d = Path(find_game_data_root(root)) / "GameModeDefinitions" / "RuleSets"
        lists = [(p.stem, set(jsonc.load(p).get("rules", [])) - {"FreePowerups", "Bananza_WithFire"})
                 for p in sorted(d.glob("*.ruleset"))]
    except Exception as e:  # pragma: no cover - data missing
        return {"ruleset": None, "flags": flags, "candidates": [], "notes": notes + [f"no rulesets: {e}"]}
    skip = re.compile(r"^(Tutorial|CardBattle|Sandbox|Practice|NewPlayerGame|Empty|Classic|Tournament_(Card|Def))")
    cands = sorted((n for n, rl in lists if rl == want and not skip.match(n)), key=lambda n: (len(n), n))
    if not want:
        cands = ["Default"] + [c for c in cands if c != "Default"]
    ruleset = cands[0] if cands else None
    if not cands:
        notes.append(f"no ruleset lists the inferred rules {sorted(want)}")
    elif len(cands) > 1:
        notes.append(f"rulesets with the inferred rules {sorted(want)}: {', '.join(cands)} (taking {ruleset})")
    return {"ruleset": ruleset, "flags": flags, "candidates": cands, "notes": notes,
            "eco_ratio": None if ratio is None else round(ratio, 3)}


# ------------------------------------------------------------------------------------------------------------------
# the record


def _round_starts(rep: ParsedReplay) -> dict[int, int]:
    """round -> start tick: the host's first HostStartingARound for round r + 1 marks the start of round r; the
    last round (no schedule after it) from the first GT that shows it."""
    starts: dict[int, int] = {}
    for m in rep.events(F.EventType.HostStartingARound):
        if m.event is None or not m.event.ok:
            continue
        r = int(m.event.fields["round"]) - 1
        if r >= 1 and r not in starts:
            starts[r] = int(m.tick)
    last = max(starts) if starts else 0
    for c in (0, 1):
        for m in rep.net_ticks(c):
            r = m.net_tick.round if m.net_tick is not None else None
            if r is not None and r > last and r not in starts:
                starts[int(r)] = int(m.tick)
    return dict(sorted(starts.items()))


def _host_schedule(rep: ParsedReplay) -> list[list[int]]:
    """[resync] every ``HostStartingARound`` message: [tick, round, client] (the host schedules round r + 1 when
    round r starts and again when a field completes it; a spectator reseeds the towers at each arrival)."""
    out = []
    for m in rep.events(F.EventType.HostStartingARound):
        if m.event is None or not m.event.ok:
            continue
        out.append([int(m.tick), int(m.event.fields["round"]), int(m.client)])
    return out


def mirror_inputs(rec: dict[str, Any]) -> list[Any]:
    """[resync] The spectator mirror inputs of a replay record, from what the replay carries (the trace deriver's
    [spectator] inputs, ``trace.inputs.derive_actions``; ``trace.propos`` replays a replay record with them in
    spectator mode):

    * ``HostStartRound(r)`` by player 0 at each round start of ``rounds`` (round 1 too: a spectator starts no round by
      itself; the record's start tick = the host's first ``HostStartingARound`` for r + 1, the trace's round record
      within 1-3 ticks, ``docs/live/REPLAY_DUMP_2026-10-29.md`` §7c);
    * ``HostRoundScheduled(r)`` by player 0 at each ``HostStartingARound`` of ``host_schedule`` (the towers' reseed;
      records of extractor version 1 have no ``host_schedule``: one per round start, round + 1);
    * ``SetLives(lives)`` by player s at each event-9 change of ``lives`` (exact: the owner's own value);
    * ``SetCash(cash, income)`` by player s at each GT sample of ``series`` (the sender's own ledger, about every 2 s;
      entering that tick, the sample's tick being the sender's clock).

    Returned sorted by (tick, player) with the input type order above inside a tick."""
    from bloonsim.match import actions as A_
    from bloonsim.trace import inputs as I

    out: list[tuple[int, int, int, Any]] = []
    for r in rec.get("rounds") or []:
        t = (r.get("start") or [None])[0]
        if t is not None and int(r["round"]) >= 1:
            out.append((int(t), 0, 0, A_.HostStartRound(int(r["round"]))))
    sched = rec.get("host_schedule")
    if sched is None:
        sched = [[int(r["start"][0]), int(r["round"]) + 1, 0] for r in rec.get("rounds") or []
                 if (r.get("start") or [None])[0] is not None]
    for t, rnd, _c in sched:
        out.append((int(t), 0, 1, A_.HostRoundScheduled(int(rnd))))
    for s in (0, 1):
        for t, v in (rec.get("lives") or {}).get(str(s), [])[1:]:
            out.append((int(t), s, 2, A_.SetLives(int(v))))
        for row in (rec.get("series") or {}).get(str(s), []):
            if row[1] is None:
                continue
            out.append((int(row[0]), s, 3, A_.SetCash(float(row[1]), None if row[2] is None else float(row[2]))))
    out.sort(key=lambda e: (e[0], e[1], e[2]))
    return [I.TimedAction(t, p, a) for t, p, _k, a in out]


def _r2(x: Any) -> float | None:
    return None if x is None else round(float(x), 2)


def extract(rep: ParsedReplay, path: Path | None = None, gd: "GameData | None" = None
            ) -> tuple[dict[str, Any], dict[str, Any]]:
    """(match record, timed-inputs JSON) of one parsed replay (:mod:`bloonsim.trace.dataset` schema)."""
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.trace import dataset as DS
    from bloonsim.trace import inputs as I
    from bloonsim.trace.setup import resolve_map_name

    gd = gd or load_game_data()
    md = rep.metadata
    src = md.source or {}
    mid = str(md.match_id or src.get("match_id") or (Path(path).name.split(".")[0] if path else md.sha256[:16]))
    room = None
    if any(src.get(k) for k in ("room_name", "room_icon", "room_crc")):
        room = {"name": src.get("room_name") or "", "crc": int(src.get("room_crc") or 0),
                "icon": src.get("room_icon") or ""}
    mode, mode_how = mode_of_room(room)
    inf = infer_ruleset(rep, mode, gd)
    notes = [f"mode: {mode_how}"] + [f"ruleset: {n}" for n in inf["notes"]]
    map_name = resolve_map_name(md.map, [m[0] for m in gd.map_list]) if md.map else None
    if md.map and map_name is None:
        map_name = md.map
        notes.append(f"map {md.map!r} is not a bloonsim map name")
    starts = _round_starts(rep)
    start_lives = int(getattr(gd.rules, "start_lives", 0) or 150)
    defs = {s.name: s for s in gd.sends}

    def round_of(tick: int) -> tuple[int, int]:
        return DS.round_of(starts, tick)

    placed: list[list[dict[str, Any]]] = [[], []]
    ordinal: list[dict[int, int]] = [{}, {}]  # game tower id -> placement ordinal
    refs: list[dict[int, int]] = [{}, {}]  # game tower id -> the inputs file's ordinal reference
    decisions: list[dict[str, Any]] = []
    sends: list[dict[str, Any]] = []
    counts: list[dict[str, dict[str, int]]] = [{}, {}]
    timed: list[Any] = []
    for a in rep.actions:
        p = int(a.player)
        if p not in (0, 1):
            continue
        act = a.action
        typ = type(act).__name__
        t = int(a.tick)
        r, dt = round_of(t)
        if typ == "ActivatePower":
            # events 32 / 33 carry no power name (the mapping says TowerPower_Boost / BloonPower_Boost): the
            # player's loadout holds one Tower / one Bloon power, the one used (DUCURTR: TowerPower_BigBloonBeatdown
            # and TowerPower_BigBloonBuster, as traced)
            prefix = BOOST_EVENT_PREFIX.get(a.event_type)
            own = [x for x in (md.players[p].powers if p < len(md.players) else []) if prefix and x.startswith(prefix)]
            if len(own) == 1 and own[0] != act.power:
                act = A.ActivatePower(own[0], act.x, act.y, act.target_tower_id)
        if typ == "PlaceTower" and a.game_tower_id is not None:
            ordinal[p][int(a.game_tower_id)] = len(placed[p])
            refs[p][int(a.game_tower_id)] = I.ordinal_ref(len(placed[p]))
        timed.append(I.TimedAction(t, p, remap_tower_ids(act, refs[p])))
        if typ == "SetAimPoint":
            c = counts[p].setdefault(str(r), {})
            c[typ] = c.get(typ, 0) + 1
            continue
        if typ not in DS.DECISION_TYPES:
            continue
        e: dict[str, Any] = {"tick": t, "p": p, "r": r, "dt": dt, "type": typ}
        tid = getattr(act, "tower_id", None)
        if tid is not None:
            k = ordinal[p].get(int(tid))
            e["tower"] = k
            if k is not None:
                e["tower_type"] = placed[p][k]["type"]
        if typ == "PlaceTower":
            e["tower"] = len(placed[p])
            e["tower_type"] = act.tower
            e["x"], e["y"] = round(float(act.x), 2), round(float(act.y), 2)
            placed[p].append({"type": act.tower, "tiers": [0, 0], "sold": False})
        elif typ == "UpgradeTower":
            e["path"] = int(act.path)
            k = e.get("tower")
            if k is not None:
                tw = placed[p][k]
                tw["tiers"][act.path] += 1
                e["tier"] = tw["tiers"][act.path]
                e["tiers"] = list(tw["tiers"])
                e["upgrade"] = DS._upgrade_name(gd, tw["type"], act.path, e["tier"])
        elif typ == "SellTower":
            k = e.get("tower")
            if k is not None:
                placed[p][k]["sold"] = True
        elif typ == "SendBloons":
            e["bloonset"] = act.bloonset
            e["camo"], e["regen"] = bool(act.camo), bool(act.regrow)
            sd = defs.get(act.bloonset)
            if sd is not None:
                e["bloon"], e["count"] = sd.bloon, int(sd.quantity)
                e["cost"], e["eco"] = float(sd.cost), float(sd.income_change)
            msg = rep.messages[a.message_index] if 0 <= a.message_index < len(rep.messages) else None
            wid = msg.event.fields.get("wave_id") if msg is not None and msg.event is not None else None
            sends.append({"tick": t, "p": p, "r": r, "dt": dt, "bloonset": act.bloonset,
                          "bloon": sd.bloon if sd else None, "count": int(sd.quantity) if sd else None,
                          "interval": None, "camo": bool(act.camo), "regen": bool(act.regrow),
                          "cost": float(sd.cost) if sd else None, "eco": float(sd.income_change) if sd else None,
                          "arrive": None, "head": None, "end": None, "queue_pos": None, "wave_id": wid})
        elif typ == "ActivatePower":
            e["power"] = act.power
            pd = gd.powers.get(act.power)
            e["category"] = pd.category if pd is not None else ""
            if act.x is not None:
                e["x"], e["y"] = round(float(act.x), 2), round(float(act.y), 2)
            if act.target_tower_id is not None and int(act.target_tower_id) in ordinal[p]:
                e["target_tower"] = ordinal[p][int(act.target_tower_id)]
        elif typ == "SetTargeting":
            e["mode"] = act.mode
        elif typ == "UseAbility":
            e["slot"] = act.slot
            if act.target_tower_id is not None and int(act.target_tower_id) in ordinal[p]:  # [overclock] the pick
                e["target_tower"] = ordinal[p][int(act.target_tower_id)]
        elif typ == "TowerCommand":
            e["command"] = act.command
            e["args"] = [x if not isinstance(x, float) else round(x, 2) for x in act.args]
        decisions.append(e)
    for m in rep.events(F.EventType.OpponentCollectedCollectable):
        if m.client in (0, 1) and m.event is not None and m.event.ok:
            c = counts[m.client].setdefault(str(round_of(int(m.tick))[0]), {})
            c["CollectAt"] = c.get("CollectAt", 0) + len(m.event.fields.get("collectable_ids") or ())
    # lives, series, round state
    lives = {s: [[0, start_lives]] + [[int(t), int(v)] for t, v in rep.lives_timeline(s)] for s in (0, 1)}
    series: dict[str, list] = {}
    gts: dict[int, list[tuple[int, Any]]] = {}
    for s in (0, 1):
        gts[s] = [(int(m.tick), m.net_tick) for m in rep.net_ticks(s) if m.net_tick is not None]
        lt = lives[s]
        series[str(s)] = [[t, _r2(nt.cash), _r2(nt.income), _lives_at(lt, t)] for t, nt in gts[s]]
    round_state: dict[str, dict[str, Any]] = {}
    for s in (0, 1):
        ticks = [t for t, _ in gts[s]]
        rs: dict[str, Any] = {}
        for r, t in starts.items():
            i = bisect.bisect_right(ticks, t) - 1
            nt = gts[s][i][1] if i >= 0 else None
            standing = _standing(decisions, s, t)
            rs[str(r)] = {"tick": t, "cash": _r2(nt.cash) if nt else None, "income": _r2(nt.income) if nt else None,
                          "lives": _lives_at(lives[s], t), "board_spent": None, "towers": len(standing),
                          "farms": sum(1 for x in standing if x in FARM_TOWERS)}
        round_state[str(s)] = rs
    players = []
    for s in (0, 1):
        pi = md.players[s] if s < len(md.players) else None
        towers = list(pi.towers) if pi else []
        powers = list(pi.powers) if pi else []
        players.append({"slot": s, "side": ("left", "right")[s], "towers": towers, "powers": powers,
                        "powers_sim": powers,
                        "lottery": str(towers[3]) if len(towers) == 4 and mode != "CardBattle" else None,
                        "name": pi.name if pi else None, "rank": None, "rank_date": None, "rank_board": None})
    final_lives = [lives[s][-1][1] for s in (0, 1)]
    ended = {"OpponentDied": "lives", "OpponentSurrendered": "surrender", "Disconnected": "disconnect",
             "lives<=0": "lives"}.get(md.end_reason or "", "replay_end")
    leader = None if final_lives[0] == final_lives[1] else (0 if final_lives[0] > final_lives[1] else 1)
    last_tick = max([a.tick for a in rep.actions] + [m.tick for m in rep.messages if m.client in (0, 1)] + [0])
    pwf = inf["flags"].get("PlayWithFire")
    inputs_json = I.to_json(timed, I.REF_ORDINAL, notes + ["tower ids the replay never placed are kept as the "
                                                           "game's (positive) ids"])
    rec: dict[str, Any] = {
        "schema": DS.SCHEMA, "schema_version": DS.SCHEMA_VERSION, "extractor_version": REPLAY_EXTRACTOR_VERSION,
        "extractor": SOURCE_KIND, "match_id": mid, "kind": KIND, "map": map_name, "sides": ["left", "right"],
        "mode": mode, "ruleset": inf["ruleset"], "rules": [], "ruleset_inference": inf,
        "sends_attributed": not bool(pwf),
        "spectating": None, "local_slot": None, "recorded_every": None, "tick_offset": 0, "ticks": [0, int(last_tick)],
        "lottery_tower": any(pl["lottery"] for pl in players), "players": players, "room": room,
        "attribution": {"status": "no_entry", "source": None, "entry_sha256": None},
        "rounds": [{"round": r, "start": [t, t]} for r, t in starts.items()],
        "host_schedule": _host_schedule(rep),
        "series": series, "round_state": round_state, "lives": {str(s): lives[s] for s in (0, 1)},
        "actions": decisions, "sends": sends, "counts": {str(s): counts[s] for s in (0, 1)},
        "result": {"final_lives": final_lives, "final_round": int(md.rounds_reached or (max(starts) if starts else 0)),
                   "winner": md.winner, "ended": ended, "end_reason": md.end_reason, "leader": leader},
        "derive_notes": notes,
        "source": {"replay": path.name if path else None, "dir": path.parent.name if path else None,
                   "size": path.stat().st_size if path else None, "format_version": None,
                   "game": ("BTDB-Steam " + str(src["game_version"])) if src.get("game_version") else None,
                   "uuid": src.get("game_build"), "unix_time": (int(src["created_at_ms"]) // 1000
                                                                if src.get("created_at_ms") else None),
                   "kind": SOURCE_KIND,
                   "meta": {k: src.get(k) for k in ("source", "captured_at", "created_at_ms", "sha256", "hook",
                                                    "nk_error", "game_version")},
                   "header": md.header, "messages": md.message_count, "sha256": md.sha256,
                   "tick_base": md.tick_base},
    }
    rec["fingerprint"] = {"inputs_sha256": DS.sha256_json(inputs_json), "actions_sha256": DS.sha256_json(decisions),
                          "sends_sha256": DS.sha256_json(sends)}
    return rec, inputs_json


def _lives_at(lives: Sequence[Sequence[int]], tick: int) -> int | None:
    """The latest lives value at or before ``tick`` (``dataset_tables._lives_at``'s rule)."""
    v = None
    for t, l in lives:
        if t <= tick:
            v = int(l)
        else:
            break
    return v


def _standing(decisions: Sequence[dict[str, Any]], p: int, tick: int) -> list[str]:
    """Tower types of player ``p`` standing at ``tick`` (placed before it, not sold before it)."""
    alive: dict[int, str] = {}
    for e in decisions:
        if e["tick"] > tick:
            break
        if e["p"] != p:
            continue
        if e["type"] == "PlaceTower":
            alive[e["tower"]] = e["tower_type"]
        elif e["type"] == "SellTower" and e.get("tower") is not None:
            alive.pop(e["tower"], None)
    return list(alive.values())


def replay_files(root: Path) -> list[Path]:
    """``<root>/*.btdbreplay`` (the dylib's and capture.py's layout), sorted."""
    root = Path(root)
    return sorted(root.glob("*.btdbreplay")) if root.is_dir() else []


def ingest(path: str | Path, ds: str | Path, gd: "GameData | None" = None) -> dict[str, Any]:
    """Parse one replay file, extract its record and store it in the dataset ``ds`` (manifest entry with the
    replay's sha256 and :data:`REPLAY_EXTRACTOR_VERSION`). Returns the record."""
    from bloonsim.trace import dataset as DS

    path = Path(path).resolve()
    rep = load_replay(path)
    rec, inputs_json = extract(rep, path, gd)
    entry = DS.store(Path(ds), rec, inputs_json, path)
    entry.update(source_kind=SOURCE_KIND, extractor_version=REPLAY_EXTRACTOR_VERSION,
                 sidecar_sha256=DS.sha256_file(sidecar_path(path)) if sidecar_path(path).is_file() else None)
    man = DS.load_manifest(Path(ds))
    man["matches"][rec["match_id"]] = entry
    DS._write_atomic(Path(ds) / DS.MANIFEST, json.dumps(man, indent=1, sort_keys=True))
    return rec
