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
  placed tower with the sim's names: flight_mode, move_target, patrol, flight_path (the Ace's path button, as the
  delta from its previous path: ``mapping`` [ace-path]); redeploy and switch_hand as the replay names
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

* ``actions[].cash_before`` / ``income_before`` and ``sends[].cash_before`` / ``income_before`` ([cash], 2026-10-31):
  the player's last GT sample before the decision (in message order: a decision's tick comes from its arrival time),
  corrected by the player's own purchases (GameData prices, x1.5 in the opponent's Price Gouge window), sells
  (SellPriceModifier of the priced spend), sends (cost, eco x the ruleset's multipliers) in between and the payouts
  crossed (the GiveCashTimer recurrence, its phase fitted per player on the GT intervals: :func:`fit_payout_shift`);
  before the first sample the ruleset's starting cash / income. Not seen: bananas collected and other cash from towers
  or powers in between (a farm player's cash_before is low by what it collected since the sample), aura discounts,
  Defense-mode eco buys, CardBattle prices; a span with an unpriced purchase leaves the fields None. Checked on the
  310 replays by predicting each GT sample from the previous one (``docs/live/REPLAY_DUMP_2026-10-29.md`` §7g).

Left null (:data:`NULL_FIELDS`, not in a replay): ``sends[].arrive`` / ``head`` / ``end`` / ``queue_pos`` /
``interval`` (no receiver queue), ``round_state[].board_spent``, ``players[].rank`` / ``rank_date`` / ``rank_board``,
``attribution`` (no picker entry), ``spectating`` / ``local_slot`` (no recording client), ``derive_notes`` hold the
inference notes instead, SellTower ``sacrificed``.
"""

from __future__ import annotations

import bisect
import dataclasses
import json
import math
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
#: 3 (2026-10-31, replay-cash): ``actions[]`` / ``sends[]`` ``cash_before`` / ``income_before`` from the GT series
#: corrected by the player's own purchases, sells, sends and payouts in between ([cash])
#: 4 (2026-10-31, replay-ace-modes): an Ace's event 24 is its path button -> ``flight_path <delta>`` (``mapping``
#: [ace-path]), no longer ``flight_mode FollowPath / Patrol`` and ``flight_path 0``
#: 5 (2026-10-31, replay-subtower-ids): the engine-side event 27s on aircraft ids the stream never listed (the
#: opponent's echo of an Ace / Heli Pilot build-time target, launched planes) are not inputs; an Engineer sentry's
#: targeting names a sub-tower ref (``trace.inputs.subtower_ref``) (``mapping`` [sub-ids]); the counts are a
#: ``derive_notes`` line
#: 6 (2026-11-06, W1 positions v6): [seeds] the owner's tower RNG of every build (event 15 ``seed`` ->
#: ``PlaceTower.rng_state``, applied on a mirror field only) and the round-factory seed of every
#: ``HostStartingARound`` (event 13 ``seed`` -> ``host_schedule`` 4th column -> ``HostRoundScheduled.seed``);
#: [bananas] ``bananas`` per slot and round: the event-31 collects against the bananas the farms standing in that
#: round drop (:func:`banana_table`)
#: 7 (2026-11-13, lives-dx): [recv-tick] every input that acts on the other player's field (``SendBloons``: event 18;
#: a cross-field ``ActivatePower``: :func:`acts_on_opponent`) also carries ``tick_recv`` in the inputs file: its
#: message's relay time on the RECEIVER's game clock (``parser.GameClocks``); ``tick`` stays the sender's stamp
#: 8 (2026-11-13, retime): [opp-ref] a TargetTower power acting on the opponent (Knock Out) names the victim's tower
#: by HIS placement ordinal (``trace.inputs.opp_ordinal_ref``), no longer the raw game id (it was remapped with the
#: caster's map, which never holds the victim's tower)
#: 9 (2026-11-13, sim-audit): [collects] every banana / collectable pickup of a client (event 31) with its tick, the
#: game's collectable ids and their decoding (dropping tower's placement ordinal, round, index: ``collects``,
#: :func:`collect_events`); ``players.pro`` replays them instead of its own clicks
#: 10 (2026-11-13, sim-audit): ``mapping`` [sacrifice] the 16 messages of the towers a Temple Of The Monkey God upgrade
#: sacrifices are not SellTower inputs; [overclock-echo] an event 30 on the other client's tower (the receiver's echo
#: of the opponent's Overclock pick) is not an input; 11: [clock-stall] a message sent while its client's game clock
#: stood still between two GTs is stamped on the resumed clock (``parser.CLOCK_STALL_S``)
#: 12 (2026-11-13, sim-audit): [end-tick] ``result.end_tick``, the tick of the message that ended the match
#: (``parser.MatchMetadata.end_tick``); [modified-client] ``modified_client`` ``{slot: reasons}``
#: (:func:`modified_client`)
#: 13 (2026-11-13, ladder-rec): [ledger] the record's cash fields from the record-side cash rules
#: (``replay.ledger``): a send's ``cost`` with CamoCostMod / RegenCostMod on a non-MOAB send (:func:`send_cost`;
#: v12 held the definition's cost); ``cash_before`` / ``income_before`` (:func:`fill_cash_ledger`) also moved by
#: pickups valued per collectable id, round-start tower payments (Wired Funds, a bank's income), the opponent's
#: Eco Choke / Eco Nerf, economy powers, Salted Wounds' leak income, the Monkey Village aura in prices, bank sales
#: and withdrawals; ``bananas`` values with ``CollectableIncomeMul``. Inputs files unchanged
#: 14 (2026-11-13, ladder-rec round 4): [ledger] the withdrawals behind ``cash_before``: a jump a decision / pickup
#: stamped after the sample that holds it explains is no withdrawal (``ledger.STAMP_JITTER_TICKS``); one bank's jump
#: below its rule balance (down to ``ledger.WITHDRAW_LOW_SHARE``) is one, the bank emptied. Inputs files unchanged
#: 15 (2026-11-13, ladder-rec round 5): [leak-reports] ``leak_reports`` (event 63, :func:`leak_reports`): the
#: Salted Wounds victim's batched leak reports; ``cash_before`` credits the caster's leak income at them
#: 16 (2026-11-13, ladder-rec round 6): [ledger] the withdrawals behind ``cash_before``: a bank sale's balance off
#: its interval's midpoint (within the half-width + WITHDRAW_TOL) is no withdrawal; [bank-stamp] a withdrawal with a
#: decision / pickup stamp beside it (``ledger.WITHDRAW_STAMP_BESIDE``). Inputs files unchanged
#: 17 (2026-11-13, sim-audit round 10): [bank-swap] the low bound of a bank weapon swapped in mid-round holds the one
#: deposit on the tick after the swap (WINDUP, then a deposit; trace swamp 132955 s1) and none after it that round.
#: Inputs files unchanged
#: 18 (2026-11-13, sim-audit round 12): [bank-cycle] behind ``cash_before``: a bank's deposits one cycle of
#: ``ceil(window / MaxShots * 60) + 1`` ticks apart (``ledger.bank_cycle_ticks``, the engine's and the trace's cadence).
#: Inputs files unchanged
REPLAY_EXTRACTOR_VERSION = 18
SOURCE_KIND = "replay"
NULL_FIELDS = ("sends[].arrive", "sends[].head", "sends[].end", "sends[].queue_pos", "sends[].interval",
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
    """[resync] every ``HostStartingARound`` message: [tick, round, client, seed] (the host schedules round r + 1 when
    round r starts and again when a field completes it; a spectator reseeds the towers at each arrival). [seeds] v6:
    ``seed`` is the message's round-factory seed (None when the field did not decode)."""
    out = []
    for m in rep.events(F.EventType.HostStartingARound):
        if m.event is None or not m.event.ok:
            continue
        seed = m.event.fields.get("seed")
        out.append([int(m.tick), int(m.event.fields["round"]), int(m.client), None if seed is None else int(seed)])
    return out


def collect_events(rep: ParsedReplay, ordinal: Sequence[dict[int, int]] | None = None) -> dict[str, list[list[Any]]]:
    """[collects] v9: per collecting client ``"0"`` / ``"1"`` every ``OpponentCollectedCollectable`` (event 31):
    ``[tick, [game collectable ids, increasing], [[placement ordinal | None, round, index], ...]]``, the tick on the
    collector's own clock (the message's stamp, like every other input of that client). A collectable id is not a
    counter: it is ``(dropping tower's game id << 32) | (round << 16) | index`` (DUDOHXT: 711 << 32 | 1 << 16 | 1 is
    the 2nd banana of round 1 of the farm built as game tower 711; every high word of the 310 replays is one of the
    collector's own tower ids), so each id is decoded to the dropping tower's placement ordinal (``ordinal``: the
    extractor's game tower id -> ordinal map), the round and the drop's index in that round (``players.pro`` (n))."""
    out: dict[str, list[list[Any]]] = {"0": [], "1": []}
    for m in rep.events(F.EventType.OpponentCollectedCollectable):
        if m.client not in (0, 1) or m.event is None or not m.event.ok:
            continue
        ids = sorted(int(x) for x in (m.event.fields.get("collectable_ids") or ()))
        if not ids:
            continue
        om = ordinal[m.client] if ordinal is not None else {}
        keys = [[om.get(i >> 32), (i >> 16) & 0xFFFF, i & 0xFFFF] for i in ids]
        out[str(m.client)].append([int(m.tick), ids, keys])
    for v in out.values():
        v.sort(key=lambda e: e[0])
    return out


def leak_reports(rep: ParsedReplay) -> dict[str, list[list[int]]]:
    """[leak-reports] v15: per sending client ``"0"`` / ``"1"`` (the victim of a Salted Wounds, whose game's reporter
    copy of ``CGiveCashForLeaksTask`` batches its leaks and sends them once a second,
    ``engine.tasks.powers_economy.live_cash_for_leaks``) every non-empty ``OpponentBloonLeaks`` (event 63):
    ``[tick, leaks, rbe]`` (fields u0c, u10; the caster is paid ``IncomePerRBE x rbe`` on its arrival). The tick is
    the message's stamp."""
    out: dict[str, list[list[int]]] = {"0": [], "1": []}
    for m in rep.events(F.EventType.OpponentBloonLeaks):
        if m.client not in (0, 1) or m.event is None or not m.event.ok:
            continue
        leaks = int(m.event.fields.get("u0c") or 0)
        rbe = int(m.event.fields.get("u10") or 0)
        if leaks or rbe:
            out[str(m.client)].append([int(m.tick), leaks, rbe])
    for v in out.values():
        v.sort(key=lambda e: e[0])
    return out


def mirror_inputs(rec: dict[str, Any], *, seeds: bool = True) -> list[Any]:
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

    [seeds] A v6 ``host_schedule`` row carries the message's round seed (4th column): ``HostRoundScheduled(r,
    seed=...)`` unless ``seeds`` is False (the first-divergence report's "seeds off" replay).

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
    for row in sched:
        t, rnd = row[0], row[1]
        seed = row[3] if seeds and len(row) > 3 and row[3] is not None else None
        out.append((int(t), 0, 1, A_.HostRoundScheduled(int(rnd), seed=None if seed is None else int(seed))))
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


# ------------------------------------------------------------------------------------------------------------------
# [cash] cash_before / income_before from the GT series, corrected by the player's own purchases, sells and sends


#: GT intervals used to fit a player's payout phase (:func:`fit_payout_shift`)
PAYOUT_FIT_INTERVALS = 400
#: the opponent's Price Gouge (``WeaponDefinitions/SabotagePower/SabotagePower_PriceGouge.weapon``): every tower of
#: the victim (placed or placing) holds ``Cost`` x1.5 for 15 s (DurationTime 15, ModifyNewlySpawnedTowers)
PRICE_GOUGE = ("SabotagePower_PriceGouge", 1.5, 15 * 60)


def _roundf(v: float) -> float:
    """C ``roundf`` (halves away from zero), ``match.match._roundf``."""
    return float(math.floor(v + 0.5)) if v >= 0.0 else -float(math.floor(-v + 0.5))


def buy_price(rules: Any, towers: Any, kind: str, tower: str | None, path: int = 0, tier: int = 0,
              rnd: int = 0, cost_mult: float = 1.0) -> float | None:
    """What a placement (``kind`` "place") or an upgrade to ``tier`` on ``path`` costs, as ``match.match.tower_price``
    computes it with ``cost_mult`` as the buying tower's only Cost modifier (Price Gouge; no aura discounts: a replay
    has no board): the base price x PriceModifier (an upgrade price ``roundf``-ed), the RoundPriceModifier term of
    round ``rnd``, x ``cost_mult``, rounded to a multiple of 5. None when the tower or the upgrade is unknown."""
    from bloonsim.f32 import f32

    td = towers.get(tower) if tower is not None else None
    if td is None:
        return None
    if kind == "place":
        base = float(td.base_cost)
    else:
        prices = td.upgrade_prices
        if not (0 <= path < len(prices) and 1 <= tier <= len(prices[path])):
            return None
        base = float(prices[path][tier - 1])
    p = f32(f32(base) * f32(float(rules.price_modifier)))
    if kind != "place":
        p = f32(_roundf(p))
    rpm = f32(float(getattr(rules, "round_price_modifier", 0.0) or 0.0))
    if rpm:
        n = max(int(rnd), 1) - 1
        if getattr(rules, "compound_round_price", False):
            for _ in range(n):
                p = f32(p + f32(p * rpm))
        else:
            p = f32(p + f32(f32(float(n)) * f32(rpm * p)))
    if cost_mult != 1.0:
        p = f32(p * f32(float(cost_mult)))
    return float(int(f32(_roundf(f32(p / f32(5.0))) * f32(5.0))))


def send_cost(rgd: "GameData", sd: Any, camo: bool, regrow: bool) -> float:
    """[ledger] v13: a send's cost as ``match.sends.quote`` computes it without spawn modifiers: ``f32(m x Cost)`` with
    ``m = CamoCostMod`` (camo) ``x RegenCostMod`` (regrow), float32, on a non-MOAB send only (``CalculateSetCost``;
    the Default rules: 2.2 / 1.8: DUEKFFT/1 WhiteSpaced1 regrow 90 -> 162). Before v13 the definition's cost."""
    from bloonsim.f32 import f32
    from bloonsim.match.sends import is_moab_class

    rules = rgd.rules
    m = 1.0
    if not is_moab_class(rgd, sd.bloon):
        if camo:
            m = f32(m * f32(rules.camo_cost_mod))
        if regrow:
            m = f32(m * f32(rules.regen_cost_mod))
    return float(f32(m * f32(float(sd.cost))))


def cash_deltas(decisions: Sequence[dict[str, Any]], price: Any, sell_value: Any, eco_mul: float = 1.0
                ) -> list[tuple[float | None, float]]:
    """Per decision (cash change, income change) it causes for its player: PlaceTower / UpgradeTower ``-price(e)``,
    SellTower ``+sell_value(spent)`` with ``spent`` the tower's priced placement and upgrades, SendBloons ``-cost`` and
    ``eco x eco_mul`` income, WithdrawBank unknown, everything else nothing. An unknown cash change is None (an
    unpriced tower or upgrade, a sell of a tower with an unpriced purchase, a send without a definition)."""
    spent: list[dict[int, float | None]] = [{}, {}]
    out: list[tuple[float | None, float]] = []
    for e in decisions:
        typ, p, k = e["type"], int(e["p"]), e.get("tower")
        cash: float | None = 0.0
        inc = 0.0
        if typ in ("PlaceTower", "UpgradeTower"):
            cost = price(e)
            cash = None if cost is None else -float(cost)
            if k is not None:
                if typ == "PlaceTower":
                    spent[p][k] = cost
                else:
                    prev = spent[p].get(k)
                    spent[p][k] = None if prev is None or cost is None else prev + cost
        elif typ == "SellTower":
            s = spent[p].get(k) if k is not None else None
            v = sell_value(s) if s is not None else None
            cash = None if v is None else float(v)
        elif typ == "SendBloons":
            cash = None if e.get("cost") is None else -float(e["cost"])
            inc = float(e.get("eco") or 0.0) * eco_mul
        elif typ == "WithdrawBank":
            cash = None
        out.append((cash, inc))
    return out


def _timeline(decisions: Sequence[dict[str, Any]], series: dict[str, Sequence[Sequence[Any]]], p: int,
              order: dict[str, Any] | None = None) -> tuple[list[tuple[int, float, float]], list[tuple], list[int],
                                                            list[tuple]]:
    """Player p's GT samples and decisions on one order: (rows [(tick, cash, income)], their keys, p's decision
    indices in key order, their keys). Without ``order``: by tick, a sample after its own tick's decisions. With
    ``order`` ({"decisions": message index per decision, "samples": {p: message index per series row}}): by message
    order (arrival), which is the order the sender sent them in."""
    raw = list(series.get(str(p), []))
    keep = [k for k, r in enumerate(raw) if r[1] is not None and r[2] is not None]
    rows = [(int(raw[k][0]), float(raw[k][1]), float(raw[k][2])) for k in keep]
    own = [i for i, e in enumerate(decisions) if int(e["p"]) == p]
    if order is None:
        skeys = [(r[0], 1, 0) for r in rows]
        okey = {i: (int(decisions[i]["tick"]), 0, i) for i in own}
    else:
        sm = order["samples"][p]
        skeys = [(int(sm[k]),) for k in keep]
        okey = {i: (int(order["decisions"][i]),) for i in own}
    own.sort(key=okey.__getitem__)
    return rows, skeys, own, [okey[i] for i in own]


def fit_payout_shift(decisions: Sequence[dict[str, Any]], series: dict[str, Sequence[Sequence[Any]]],
                     deltas: Sequence[tuple[float | None, float]], p: int, base: Sequence[int], period_ticks: int,
                     max_intervals: int = PAYOUT_FIT_INTERVALS, order: dict[str, Any] | None = None
                     ) -> tuple[int, int, int]:
    """[cash] The payout phase of player p on its own clock: the shift s (in [-period/2, period/2)) of the engine's
    payout ticks ``base`` (``analysis.eco.payout_ticks`` from a zero timer at tick 0) that explains the most GT
    intervals. An interval (consecutive samples t0 < t1, income unchanged, every own decision in between priced, no
    eco change) whose cash change minus the decisions' is k x income (k = 0, 1, 2) says "k payouts in (t0, t1]"; the
    shift that agrees with the most such intervals wins, the smallest |s| on a tie, 0 without evidence. Returns
    (shift, intervals agreeing, intervals used). Measured on 40 replays: the shift is 0 or +1 for most players (the
    payout and the GT both fall on ticks 359 / 719 ...: which side of the GT the payout lands is a one-tick question)
    and 60-100 ticks for a few."""
    rows, skeys, own, okeys = _timeline(decisions, series, p, order)
    cons: list[tuple[int, int, int]] = []
    for j in range(len(rows) - 1):
        (t0, c0, i0), (t1, c1, i1) = rows[j], rows[j + 1]
        if i0 != i1 or i0 <= 0:
            continue
        span = own[bisect.bisect_right(okeys, skeys[j]):bisect.bisect_right(okeys, skeys[j + 1])]
        if any(deltas[m][0] is None or deltas[m][1] for m in span):
            continue
        res = c1 - c0 - sum(float(deltas[m][0]) for m in span)
        k = round(res / i0)
        if k in (0, 1, 2) and abs(res - k * i0) < 0.5:
            cons.append((t0, t1, k))
        if len(cons) >= max_intervals:
            break
    if not cons:
        return 0, 0, 0
    pays = list(base)
    best = (-1, 0)
    half = period_ticks // 2
    for s in sorted(range(-half, period_ticks - half), key=abs):
        ok = sum(1 for t0, t1, k in cons
                 if bisect.bisect_right(pays, t1 - s) - bisect.bisect_right(pays, t0 - s) == k)
        if ok > best[0]:
            best = (ok, s)
    return best[1], best[0], len(cons)


def fill_cash(decisions: Sequence[dict[str, Any]], series: dict[str, Sequence[Sequence[Any]]],
              deltas: Sequence[tuple[float | None, float]], start: tuple[float, float],
              payouts: dict[int, Sequence[int]] | None = None, income_bounds: tuple[float, float] = (0.0, -1.0),
              order: dict[str, Any] | None = None) -> int:
    """Set ``cash_before`` / ``income_before`` on every decision of player p at tick t (in place; returns how many were
    set): the last GT sample of p before the decision (``series[str(p)]`` rows [tick, cash, income, lives]), plus the
    ``deltas`` (:func:`cash_deltas`) of p's own decisions after that sample and before this one, plus one payout of the
    running income for each tick of ``payouts[p]`` in (sample tick, t) (a payout at tick q is paid after q's actions,
    so a decision at q does not see it; the sample at q holds it). "Before" / "after" is :func:`_timeline`'s order:
    by tick with a sample holding its own tick's decisions, or by message order (``order``; the extractor's choice:
    a decision's tick comes from its arrival time and can lie a few ticks past the GT that already holds it). Before
    p's first sample: ``start`` (the ruleset's starting cash and income) and every earlier decision of p. Income
    changes are clamped to ``income_bounds`` (min, max; max <= 0: no cap). A span holding an unknown cash change
    leaves the decision's fields None."""
    lo_inc, hi_inc = income_bounds
    n = 0
    for p in (0, 1):
        pays = sorted(int(x) for x in (payouts or {}).get(p, ()))
        rows, skeys, own, okeys = _timeline(decisions, series, p, order)
        for k, i in enumerate(own):
            e = decisions[i]
            t = int(e["tick"])
            j = bisect.bisect_left(skeys, okeys[k]) - 1
            if j >= 0:
                t0, cash, inc = rows[j]
                first = bisect.bisect_right(okeys, skeys[j])
            else:
                t0, (cash, inc), first = -1, start, 0
            events = [(int(decisions[own[m]]["tick"]), 0, own[m]) for m in range(first, k)]
            events += [(q, 1, -1) for q in pays[bisect.bisect_right(pays, t0):bisect.bisect_left(pays, t)]]
            events.sort()
            ok = True
            for _q, kind, m in events:
                if kind:
                    cash += inc
                    continue
                dc, di = deltas[m]
                if dc is None:
                    ok = False
                    break
                cash += dc
                if di:
                    inc = max(inc + di, lo_inc)
                    if hi_inc > 0:
                        inc = min(inc, hi_inc)
            if ok:
                e["cash_before"], e["income_before"] = _r2(cash), _r2(inc)
                n += 1
            else:
                e["cash_before"] = e["income_before"] = None
    return n


def _ruleset_gd(gd: "GameData", mode: str | None, ruleset: str | None) -> "GameData":
    """The game data of the inferred (mode, ruleset) for the prices and the economy rules; ``gd`` when it does not
    load (no ruleset inferred, data missing)."""
    from bloonsim.data.gamedata import load_game_data

    if not ruleset:
        return gd
    try:
        return load_game_data(None, mode or "Arena", ruleset)
    except Exception:
        return gd


def cash_model(decisions: Sequence[dict[str, Any]], series: dict[str, Sequence[Sequence[Any]]], rgd: "GameData",
               order: dict[str, Any] | None = None) -> dict[str, Any]:
    """[cash] The inputs of :func:`fill_cash` for a record's decisions under the game data ``rgd`` of its ruleset:
    ``deltas`` ([ledger] v13: each decision priced by the record-side cash rules, ``replay.ledger.Ledger``: prices
    from :func:`buy_price` with the opponent's Price Gouge x1.5 and the first Monkey Village aura in range; sells at
    SellPriceModifier of the priced spend; sends at ``match.sends.quote``'s cost and eco with the sender's spawn
    modifiers and Monkey Town; economy powers' immediate cash / income; None for a change that is not an addition:
    Copy Eco's income copy, a bank's sale with its balance, a withdrawal), ``payouts`` per player (the GiveCashTimer
    recurrence shifted by :func:`fit_payout_shift`; None without a timer), ``shifts``, ``start`` (initial cash,
    income), ``bounds`` (MinGiveCashAmount, MaxGiveCashAmount) and ``ledger``."""
    from bloonsim.replay.ledger import Ledger

    rules = rgd.rules
    led = Ledger({"actions": decisions, "series": series}, rgd)
    deltas = [(float(d[1]), float(d[2])) if d[0] == "add" else (None, 0.0) for d in led.deltas]
    payouts = None
    shifts: list[int] = []
    period = float(rules.give_cash_timer or 0.0)
    if period > 0:
        from bloonsim.analysis.eco import payout_ticks

        p_ticks = max(1, int(round(period * 60)))
        end = max([int(e["tick"]) for e in decisions] + [int(r[0]) for s in series.values() for r in s] + [0])
        base = payout_ticks(0.0, 0, end + 2 * p_ticks, period=period)
        payouts = {}
        for p in (0, 1):
            s, _ok, _n = fit_payout_shift(decisions, series, deltas, p, base, p_ticks, order=order)
            shifts.append(s)
            payouts[p] = [q + s for q in base if q + s >= 0]
    return {"deltas": deltas, "payouts": payouts, "shifts": shifts,
            "start": (float(rules.initial_cash), float(rules.initial_income)),
            "bounds": (float(rules.min_give_cash_amount), float(rules.max_give_cash_amount)), "ledger": led}


def fill_cash_ledger(decisions: Sequence[dict[str, Any]], series: dict[str, Sequence[Sequence[Any]]], led: Any,
                     cm: dict[str, Any], order: dict[str, Any] | None = None) -> int:
    """[ledger] v13: :func:`fill_cash` with the whole record-side cash model (``replay.ledger.Ledger.move`` over the
    record's decisions, payouts, pickups, round-start tower payments, the opponent's cash multipliers, leak income,
    bank sales and withdrawals): ``cash_before`` / ``income_before`` of each decision = the last GT sample before it
    (:func:`_timeline`'s order) moved by everything in between, the decision's own tick excluded. A span holding an
    unpriced change leaves the fields None. Returns how many were set."""
    n = 0
    start = cm["start"]
    for p in (0, 1):
        pays = sorted(int(x) for x in ((cm.get("payouts") or {}).get(p) or ()))
        rows, skeys, own, okeys = _timeline(decisions, series, p, order)
        for k, i in enumerate(own):
            e = decisions[i]
            t = int(e["tick"])
            j = bisect.bisect_left(skeys, okeys[k]) - 1
            if j >= 0:
                t0, cash, inc = rows[j]
                first = bisect.bisect_right(okeys, skeys[j])
            else:
                t0, (cash, inc), first = -1, start, 0
            mv = led.move(p, int(t0), float(cash), float(inc), t, pays, decisions=[own[m] for m in range(first, k)],
                          inclusive=False)
            if mv.get("cash") is not None:
                e["cash_before"], e["income_before"] = _r2(mv["cash"]), _r2(mv["income"])
                n += 1
            else:
                e["cash_before"] = e["income_before"] = None
    return n


def _cash_fields(decisions: list[dict[str, Any]], sends: list[dict[str, Any]], send_of: Sequence[tuple[int, int]],
                 series: dict[str, list], rgd: "GameData", order: dict[str, Any] | None = None,
                 view: dict[str, Any] | None = None) -> str:
    """[cash] Fill ``cash_before`` / ``income_before`` of the decisions and copy each SendBloons decision's values to
    its send row. Returns the derive note. ``view`` ([ledger] v13: the record's ``actions``, ``series``, ``rounds``,
    ``collects``, ``lives``): :func:`fill_cash_ledger`; without it :func:`fill_cash` (decisions and payouts only)."""
    cm = cash_model(decisions, series, rgd, order)
    payouts, shifts = cm["payouts"], cm["shifts"]
    if view is not None:
        from bloonsim.replay.ledger import Ledger

        filled = fill_cash_ledger(decisions, series, Ledger(view, rgd), cm, order)
    else:
        filled = fill_cash(decisions, series, cm["deltas"], cm["start"], payouts, cm["bounds"], order)
    for i, j in send_of:
        sends[j]["cash_before"] = decisions[i].get("cash_before")
        sends[j]["income_before"] = decisions[i].get("income_before")
    ns = sum(1 for s in sends if s.get("cash_before") is not None)
    pay = f"yes (phase shift {shifts[0]} / {shifts[1]} ticks)" if payouts is not None else "no"
    return (f"[cash] cash_before / income_before from the GT series (<=120 ticks old) corrected by "
            + ("the record-side cash model ([ledger] v13: own decisions, payouts, pickups, round-start tower pay, "
               "cash multipliers, leak income, bank sales and withdrawals)" if view is not None else
               "own purchases, sells and sends")
            + f" in between; {ns} of {len(sends)} sends and {filled} of {len(decisions)} actions "
              f"filled; payout correction {pay}")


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
    rgd0 = _ruleset_gd(gd, mode, inf["ruleset"])  # [ledger] v13: the send prices of the record's ruleset
    notes = [f"mode: {mode_how}"] + [f"ruleset: {n}" for n in inf["notes"]]
    if getattr(rep, "mapping_counts", None):
        notes.append("mapping [sub-ids]: " + ", ".join(f"{k} {v}" for k, v in sorted(rep.mapping_counts.items())))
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
    send_of: list[tuple[int, int]] = []  # (decision index, send index) of each SendBloons
    dec_msg: list[int] = []  # message index of each decision ([cash]: message order)
    counts: list[dict[str, dict[str, int]]] = [{}, {}]
    timed: list[Any] = []
    # [recv-tick] v7: the receiver's clock of a cross-field input (only on the net_tick time base)
    from bloonsim.replay.parser import GameClocks

    clocks = GameClocks(rep.messages) if (md.tick_base or "net_tick") == "net_tick" else None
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
        t_recv = None
        if clocks is not None and (typ == "SendBloons" or (typ == "ActivatePower" and acts_on_opponent(gd, act.power))):
            msg = rep.messages[a.message_index] if 0 <= a.message_index < len(rep.messages) else None
            if msg is not None:
                t_recv = clocks.tick(1 - p, msg.time)
        if typ == "ActivatePower" and targets_opponent_tower(gd, act.power):
            # [opp-ref] v8: a TargetTower power on the opponent (Knock Out) names the VICTIM's tower: his placement
            # ordinal, marked as the opponent's (``trace.inputs.opp_ordinal_ref``). The stream's target id is no tower
            # id (DUEKDAF: 48271, the value Lightning Bolts carries too); the picked point is the victim's tower
            # position on the caster's screen (his field shifted one field width): :func:`picked_placement`
            k = picked_placement(placed[1 - p], act.x, act.y)
            if k is None:
                gid = act.target_tower_id
                k = ordinal[1 - p].get(int(gid)) if gid is not None else None
            played = dataclasses.replace(act, target_tower_id=None if k is None else I.opp_ordinal_ref(k))
        else:
            played = remap_tower_ids(act, refs[p])
        timed.append(I.TimedAction(t, p, played, tick_recv=t_recv))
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
            placed[p].append({"type": act.tower, "tiers": [0, 0], "sold": False, "x": float(act.x), "y": float(act.y)})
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
            cost = send_cost(rgd0, sd, bool(act.camo), bool(act.regrow)) if sd is not None else None
            if sd is not None:
                e["bloon"], e["count"] = sd.bloon, int(sd.quantity)
                e["cost"], e["eco"] = cost, float(sd.income_change)
            msg = rep.messages[a.message_index] if 0 <= a.message_index < len(rep.messages) else None
            wid = msg.event.fields.get("wave_id") if msg is not None and msg.event is not None else None
            sends.append({"tick": t, "p": p, "r": r, "dt": dt, "bloonset": act.bloonset,
                          "bloon": sd.bloon if sd else None, "count": int(sd.quantity) if sd else None,
                          "interval": None, "camo": bool(act.camo), "regen": bool(act.regrow),
                          "cost": cost, "eco": float(sd.income_change) if sd else None,
                          "arrive": None, "head": None, "end": None, "queue_pos": None, "wave_id": wid})
            send_of.append((len(decisions), len(sends) - 1))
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
        dec_msg.append(int(a.message_index))
    for m in rep.events(F.EventType.OpponentCollectedCollectable):
        if m.client in (0, 1) and m.event is not None and m.event.ok:
            c = counts[m.client].setdefault(str(round_of(int(m.tick))[0]), {})
            c["CollectAt"] = c.get("CollectAt", 0) + len(m.event.fields.get("collectable_ids") or ())
    # lives, series, round state
    lives = {s: [[0, start_lives]] + [[int(t), int(v)] for t, v in rep.lives_timeline(s)] for s in (0, 1)}
    series: dict[str, list] = {}
    gts: dict[int, list[tuple[int, Any]]] = {}
    gt_msg: dict[int, list[int]] = {}
    for s in (0, 1):
        nts = [m for m in rep.net_ticks(s) if m.net_tick is not None]
        gts[s] = [(int(m.tick), m.net_tick) for m in nts]
        gt_msg[s] = [int(m.index) for m in nts]
        lt = lives[s]
        series[str(s)] = [[t, _r2(nt.cash), _r2(nt.income), _lives_at(lt, t)] for t, nt in gts[s]]
    rgd = rgd0
    collects = collect_events(rep, ordinal)
    leaks = leak_reports(rep)
    view = {"actions": decisions, "series": series, "rounds": [{"round": r, "start": [t, t]} for r, t in starts.items()],
            "collects": collects, "lives": {str(s): lives[s] for s in (0, 1)}, "leak_reports": leaks}
    cash_note = _cash_fields(decisions, sends, send_of, series, rgd, {"decisions": dec_msg, "samples": gt_msg},
                             view=view)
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
        "collects": collects, "leak_reports": leaks,
        "series": series, "round_state": round_state, "lives": {str(s): lives[s] for s in (0, 1)},
        "actions": decisions, "sends": sends, "counts": {str(s): counts[s] for s in (0, 1)},
        "result": {"final_lives": final_lives, "final_round": int(md.rounds_reached or (max(starts) if starts else 0)),
                   "winner": md.winner, "ended": ended, "end_reason": md.end_reason, "leader": leader,
                   "end_tick": md.end_tick},
        "modified_client": modified_client(gd, decisions),
        "derive_notes": notes + [cash_note],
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
    rec["bananas"] = banana_table(rec, rgd)  # [bananas] v6
    rec["fingerprint"] = {"inputs_sha256": DS.sha256_json(inputs_json), "actions_sha256": DS.sha256_json(decisions),
                          "sends_sha256": DS.sha256_json(sends)}
    return rec, inputs_json


def modified_client(gd: "GameData", decisions: Sequence[dict[str, Any]]) -> dict[str, list[str]]:
    """[modified-client] v12: ``{slot: reasons}`` of the seats whose stream holds an input the unmodified game cannot
    send: an UpgradeTower to a tier the tower's path does not have in the game data (DUEKSOE seat 0, tick 93 before
    round 1: Monkey Apprentice to 5/5 on both paths, the tier-5 upgrades nameless, the seat's cash never falling). The
    record is kept and marked; ``dataset_tables.modified_client`` reads the flag (the pool, the tables and the
    simulator probe leave it out)."""
    out: dict[str, list[str]] = {}
    for e in decisions:
        if e.get("type") != "UpgradeTower" or e.get("tier") is None or e.get("path") is None:
            continue
        td = gd.towers.get(str(e.get("tower_type") or ""))
        if td is None:
            continue
        try:
            n = len(td.upgrade_names[int(e["path"])])
        except (IndexError, TypeError):
            n = 0
        if int(e["tier"]) > n:
            out.setdefault(str(int(e["p"])), []).append(
                f"tick {int(e['tick'])}: {e.get('tower_type')} path {int(e['path'])} tier {int(e['tier'])} "
                f"(the game has {n})")
    return out


def acts_on_opponent(gd: "GameData", power: str | None) -> bool:
    """[recv-tick] Whether a power acts on the OTHER player's field (``match.powers.activate``'s branches): a Bloon power
    whose TargetingSide is not Self (Bloon Boost and the like: the boost message fires on the receiver's field), every
    Sabotage power (event 51 -> FirePowerTasks on the victim's field) and any other power targeting the Opponent
    (EconomyPower_SaltedWounds, the Card powers Kidnap / MonkeyChill / Tax). Tower, Track, the other Economy powers and
    the Self Bloon power (CamoRegrowEfficiency) act on the caster's field."""
    pd = gd.powers.get(power) if power else None
    if pd is None:
        return False
    return ((pd.category == "Bloon" and pd.targeting_side != "Self") or pd.category == "Sabotage"
            or pd.targeting_side == "Opponent")


def targets_opponent_tower(gd: "GameData", power: str | None) -> bool:
    """[opp-ref] Whether a power picks one of the OPPONENT's towers (``placement_mode`` TargetTower acting on the
    opponent: Knock Out; ``match.powers.activate_power`` resolves its ``target_tower_id`` on the opponent's side)."""
    pd = gd.powers.get(power) if power else None
    return pd is not None and pd.placement_mode == "TargetTower" and acts_on_opponent(gd, power)


#: [opp-ref] a TargetTower power's picked point is the victim's tower position shifted by this (one field's width) on
#: the caster's screen (DUEKDAF: both Knock Outs pick (x + 240, y) of the victim's Ace exactly) ...
PICK_FIELD_W = 240.0
#: ... within this distance
PICK_TOL_PX = 1.0


def picked_placement(placed: Sequence[dict[str, Any]], x: float | None, y: float | None) -> int | None:
    """[opp-ref] The ordinal of the victim's standing (not sold) placement at the picked point (its position, or shifted
    by +-:data:`PICK_FIELD_W`, within :data:`PICK_TOL_PX`); None when none is there (no tower is guessed)."""
    if x is None or y is None:
        return None
    best: tuple[float, int] | None = None
    for k, tw in enumerate(placed):
        if tw.get("sold") or tw.get("x") is None:
            continue
        for dx in (0.0, PICK_FIELD_W, -PICK_FIELD_W):
            d = math.hypot(float(x) - dx - float(tw["x"]), float(y) - float(tw["y"]))
            if d <= PICK_TOL_PX and (best is None or d < best[0]):
                best = (d, k)
    return None if best is None else best[1]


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


def strip_seeds(actions: Sequence[Any]) -> list[Any]:
    """[seeds] The timed inputs without the v6 seeds (``PlaceTower.rng_state``, ``HostRoundScheduled.seed``): the
    first-divergence report's "seeds off" replay (the v5 inputs)."""
    import dataclasses

    out = []
    for ta in actions:
        a = ta.action
        if isinstance(a, A.PlaceTower) and a.rng_state is not None:
            ta = dataclasses.replace(ta, action=dataclasses.replace(a, rng_state=None))
        elif isinstance(a, A.HostRoundScheduled) and a.seed is not None:
            ta = dataclasses.replace(ta, action=dataclasses.replace(a, seed=None))
        out.append(ta)
    return out


#: [bananas] the eco tower types whose bananas the player collects (``economy.sells.ECO_TOWERS``)
BANANA_TOWERS = ("BananaFarm", "MonkeyBank")


def banana_drop(gd: "GameData", typ: str, p1: int, p2: int) -> tuple[float, float]:
    """[bananas] (bananas dropped per round, their $ value) of an eco tower at tiers (p1, p2): per weapon holding a
    ``Collectable`` and no ``MaxMoney`` (a bank's deposits are never collected by hand), ``MaxShots`` x the mean of
    ``MoneyRange`` x ``MoneyMultiplier`` (``economy.opponent_ledger._farm_value_uncached``'s rule)."""
    try:
        rt = gd.resolved(typ, (0,) * int(p1) + (1,) * int(p2))
    except Exception:  # noqa: BLE001 - illegal / unknown combo: no bananas
        return 0.0, 0.0
    shots = value = 0.0
    for w in rt.weapons:
        if w is None or w.params.get("MaxMoney"):
            continue
        n = float(w.params.get("MaxShots") or 1)
        for t in w.walk():
            if t.type != "Collectable":
                continue
            mr = t.params.get("MoneyRange") or [0, 0]
            try:  # [ledger] v13: x CollectableIncomeMul, truncated (``collectables._values_at_fire``)
                from bloonsim.f32 import f32

                mul = f32(float(getattr(gd.rules, "collectable_income_mul", 1.0) or 1.0))
                v = float(math.trunc(f32(f32(0.5 * (float(mr[0]) + float(mr[-1]))) * mul)))
                v = float(math.trunc(f32(v * float(t.params.get("MoneyMultiplier", 1.0) or 1.0))))
            except (TypeError, ValueError, IndexError):
                v = 0.0
            shots += n
            value += n * v
    return shots, value


def banana_table(rec: dict[str, Any], gd: "GameData") -> dict[str, dict[str, list[Any]]]:
    """[bananas] Per slot and round ``[collects, bananas, share, value]``: ``collects`` = the round's event-31
    collectables (``counts[slot][round]["CollectAt"]``), ``bananas`` = what the eco towers standing in that round
    drop (every tower alive at the round's start or placed before the next start, at its highest tiers in the
    interval: :func:`banana_drop`), ``share`` = min(1, collects / bananas) (None without bananas), ``value`` = the
    dropped $ x share (the bananas' $ the player actually took). Round 0 is the time before round 1 (a farm placed
    then fires at once)."""
    from bloonsim.trace import dataset as DS

    starts = {int(r["round"]): int((r.get("start") or [0])[0]) for r in rec.get("rounds") or []
              if (r.get("start") or [None])[0] is not None}
    counts = rec.get("counts") or {}
    acts = sorted((e for e in rec.get("actions") or [] if e.get("type") in ("PlaceTower", "UpgradeTower", "SellTower")),
                  key=lambda e: int(e["tick"]))
    drops: dict[tuple[str, int, int], tuple[float, float]] = {}
    out: dict[str, dict[str, list[Any]]] = {}
    for s in (0, 1):
        own = [e for e in acts if int(e["p"]) == s]
        by_round: dict[int, list[dict[str, Any]]] = {}
        for e in own:
            by_round.setdefault(DS.round_of(starts, int(e["tick"]))[0], []).append(e)
        keys = sorted(set(by_round) | {int(k) for k in (counts.get(str(s)) or {})} | set(starts) | {0})
        tiers: dict[int, list[Any]] = {}  # ordinal -> [type, p1, p2]
        alive: set[int] = set()
        rows: dict[str, list[Any]] = {}
        for r in keys:
            seen = set(alive)
            for e in by_round.get(r, ()):
                k = e.get("tower")
                if k is None:
                    continue
                if e["type"] == "PlaceTower":
                    tiers[int(k)] = [e.get("tower_type"), 0, 0]
                    alive.add(int(k))
                    seen.add(int(k))
                elif e["type"] == "UpgradeTower" and int(k) in tiers and e.get("tiers"):
                    tiers[int(k)][1], tiers[int(k)][2] = int(e["tiers"][0]), int(e["tiers"][1])
                elif e["type"] == "SellTower":
                    alive.discard(int(k))
            n = v = 0.0
            for k in sorted(seen):
                typ, a, b = tiers.get(k, [None, 0, 0])
                if typ not in BANANA_TOWERS:
                    continue
                key = (str(typ), int(a), int(b))
                if key not in drops:
                    drops[key] = banana_drop(gd, *key)
                n += drops[key][0]
                v += drops[key][1]
            c = int(((counts.get(str(s)) or {}).get(str(r)) or {}).get("CollectAt", 0))
            share = None if n <= 0 else min(1.0, c / n)
            if n > 0 or c:
                rows[str(r)] = [c, round(n, 2), None if share is None else round(share, 4),
                                round(v * (share or 0.0), 2)]
        out[str(s)] = rows
    return out


def replay_files(root: Path) -> list[Path]:
    """``<root>/*.btdbreplay`` (the dylib's and capture.py's layout), sorted."""
    root = Path(root)
    return sorted(root.glob("*.btdbreplay")) if root.is_dir() else []


def replay_room(path: Path) -> str:
    """The replay file's arena room name (its ``.meta.json`` ``room_name``, the record's ``room.name``), "" when it has
    no sidecar or no room."""
    sc = sidecar_path(Path(path))
    return str(json.loads(sc.read_text(encoding="utf-8")).get("room_name") or "").strip() if sc.is_file() else ""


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
