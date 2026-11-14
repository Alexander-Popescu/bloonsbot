"""The state-keyed decision dataset (PLAN §5 W1, SPEC §2.1): every pro match replayed in resync mode with a row at
every decision tick of each player.

    python3 -I tools/venv_run.py . tools/build_positions.py [--dataset DIR] [--out DIR] [--matches ID ...] [--workers 8]

**Replay.** :func:`trace.propos.replay_record` in resync mode (spectator, the record's mirror inputs: round starts,
reseeds, SetLives, SetCash every ~2 s GT sample) with ``on_state``: the row is read from the live state at each wanted
tick (before that tick's inputs), never cloned, so a match costs one forward replay. The records are the v6
re-extraction (``positions_v6/dataset``, ``tools/build_dataset.py --v6``: [seeds] ``PlaceTower.rng_state`` from
event 15, ``HostRoundScheduled.seed`` from event 13; [bananas] ``bananas``) overlaid on the main dataset.

**Rows** (one per (engine tick, player) of :func:`decision_ticks`; keys fixed, :func:`row_at`):
every PlaceTower / UpgradeTower / SellTower / SendBloons / ActivatePower / UseAbility / WithdrawBank / SetTargeting
stamp of either player gives a row for that player; each round start (+1: the round has started), each payout (+1)
and each rush's first spawn give a row for both players. ``boards`` rows are ``[type, p1, p2, x, y, targeting, id]``
(``kind == "tower"`` only, so AcePlane / sentries never count; the trailing engine id is what ``bank`` /
``abilities`` name). ``sends.on_me`` / ``on_them`` = the send queue of that field ``[queued tick, bloonset, camo,
regrow, bloons left]``, ``in_flight`` = sent waves still on the network ``[posted tick, bloonset, camo, regrow,
bloons, "on_me" | "on_them"]``. ``bank`` = ``economy.ledger.BankLedger`` over the board history of the match (no
withdrawal is on a replay's wire: a lower bound past the first withdraw). ``farm_rate`` = ``econ.farm_rate`` of the
eco towers ($/round, bank deposits included); ``banana_value`` = the non-bank bananas' $/round x the round's
collected share (``record.bananas``) + the bank deposits. ``next`` = the player's first decision action at or after
the row tick (class: :func:`action_class`). ``rush`` = the rush (``dataset_tables.rush_events``) whose window
(first send .. window end) holds the tick and that involves the player (as ``sender`` or defender). ``fidelity`` =
``propos.fidelity`` at the tick; ``native`` = why the native engine cannot fork the participant view (None: it can).

**First divergence.** The first row tick whose ``fidelity.ok`` is False (None: every row is ok). ``--report`` also
replays with the seeds stripped (``replay.record.strip_seeds`` + a seedless ``host_schedule``) and records that
tick too (``first_divergence_tick_off``).

**Calibration forks** (``calib/<match_id>.jsonl``, read by ``bloonsim.search.calibration.fit_calibration``): at every
rush's first send (the state before it), the recorded plan (``humanpos.recorded_plan`` with ``propos.fill_waves``)
forked natively against the frozen defender to the rush's window end (``KillFinder.run(plan, ())``: side "kill"), and
the resync replay's own leak over the same window with both players' recorded inputs (side "survive"); at every round
start of a field with no sends against it from 30 s before to the next start, the same two with no plan (family
``natural``). Each row carries the recorded leak (``lives_lost`` of the window).
"""

from __future__ import annotations

import bisect
import dataclasses
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Iterator, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.match.state import MatchState
    from bloonsim.trace import propos
    from bloonsim.trace.inputs import TimedAction

SCHEMA = "bloonsim-positions"
SCHEMA_VERSION = 6
DECISION_TICK_TYPES = ("PlaceTower", "UpgradeTower", "SellTower", "SendBloons", "ActivatePower", "UseAbility",
                       "WithdrawBank", "SetTargeting")  # every action of either player = a decision tick
EXTRA_TICKS = ("round_start", "payout", "rush_first_spawn")  # also a row at each of these per player
CLASSES = ("economy", "defence", "attack", "eco_send", "none")
POSITIONS_V6 = "positions_v6"
#: [base-replay] the current positions folder (``tools/build_positions.py``'s default ``--out``, ``tools/proof.py``'s
#: default ``--positions``, ``tools/build_defence_curve.py``'s): the base replay of the records dataset
#: (``league.paths.PRO_RECORDS_DATASET``, v18 since 2026-11-13; ``positions_v17_base`` holds the v17 build on the core
#: before ABI 21). The league's own readers (pool screening, reference, takeover) read ``league.paths.POOL_POSITIONS``.
POSITIONS = "positions_v18_base"
V6_DATASET = "dataset"
INDEX = "_index.json"
CALIB_DIR = "calib"
FIDELITY_MD = "fidelity.md"
#: natural-round baseline: no sends against the field from this many ticks before the round start
NATURAL_QUIET_TICKS = 1800
#: eco tower types (``economy.sells.ECO_TOWERS``)
ECO_TOWERS = ("BananaFarm", "MonkeyBank")
DEFENSIVE_POWER_CATEGORIES = ("Tower", "Track")


# ------------------------------------------------------------------------------------------------------------------
# records
# ------------------------------------------------------------------------------------------------------------------

def default_root() -> Path:
    from bloonsim.trace.dataset import default_dataset_dir

    return Path(default_dataset_dir()) / POSITIONS_V6


def load_records(ds: Path, v6: Path | None = None) -> tuple[list[dict[str, Any]], dict[str, Path]]:
    """(records, match_id -> the dataset dir its inputs file lives in): the main dataset ``ds`` with every record of
    the v6 re-extraction ``v6`` (default ``ds/positions_v6/dataset`` when it exists) in place of its v5 twin."""
    from bloonsim.trace import dataset as DS

    recs = {r["match_id"]: r for r in DS.load_matches(Path(ds))}
    where = {m: Path(ds) for m in recs}
    v6 = Path(v6) if v6 is not None else Path(ds) / POSITIONS_V6 / V6_DATASET
    if (v6 / DS.MATCHES).is_file():
        for r in DS.load_matches(v6):
            recs[r["match_id"]] = r
            where[r["match_id"]] = v6
    return [recs[k] for k in sorted(recs)], where


def _off(rec: dict[str, Any]) -> int:
    return int(rec.get("tick_offset") or 0)


def _rushes(rec: dict[str, Any]) -> list[dict[str, Any]]:
    from bloonsim.trace import dataset_tables as DT

    return DT.rush_events(rec)


def _power_category(gd: "GameData | None", power: str | None) -> str:
    if gd is None or power is None:
        return ""
    pd = gd.powers.get(power)
    return str(pd.category) if pd is not None else ""


def action_class(a: dict[str, Any], rushes: Sequence[dict[str, Any]]) -> str:
    """SPEC §2.1 ``next.class`` of a record action: eco-tower placements / tiers and WithdrawBank -> economy; other
    placements / tiers, sells, targeting, abilities, defensive (Tower / Track) powers -> defence; a SendBloons inside
    one of its sender's rush clusters (``rush_events``: first send .. last send) -> attack, else eco_send; other
    powers (Bloon, Sabotage) -> attack; Economy powers -> economy."""
    typ = a.get("type")
    if typ in ("PlaceTower", "UpgradeTower"):
        return "economy" if a.get("tower_type") in ECO_TOWERS else "defence"
    if typ == "WithdrawBank":
        return "economy"
    if typ in ("SellTower", "SetTargeting", "UseAbility"):
        return "defence"
    if typ == "SendBloons":
        t, p = int(a["tick"]), int(a["p"])
        for e in rushes:
            if int(e["sender"]) == p and int(e["tick"]) <= t <= int(e["tick"]) + int(e["span"]):
                return "attack"
        return "eco_send"
    if typ == "ActivatePower":
        cat = a.get("category") or ""
        if cat in DEFENSIVE_POWER_CATEGORIES:
            return "defence"
        return "economy" if cat == "Economy" else "attack"
    return "none"


def _payout_ticks(rec: dict[str, Any], end: int) -> list[int]:
    """Engine ticks of the payouts (both mirrors pay on the sim's own timer from tick 0: ``analysis.eco``)."""
    from bloonsim.analysis.eco import payout_ticks
    from bloonsim.trace.propos import game_data

    try:
        period = float(game_data(rec).rules.give_cash_timer or 6.0)
    except Exception:  # noqa: BLE001 - no game data: the default timer
        period = 6.0
    return [int(t) for t in payout_ticks(0.0, 0, int(end), period=period)]


def _last_tick(rec: dict[str, Any]) -> int:
    return int((rec.get("ticks") or [0, 0])[1]) - _off(rec)


def decision_ticks(rec: dict[str, Any], *, every_payout: bool = True) -> list[tuple[int, int]]:
    """Sorted unique (engine tick, player) of the rows (module docstring)."""
    off = _off(rec)
    end = _last_tick(rec)
    out: set[tuple[int, int]] = set()
    for a in rec.get("actions") or []:
        if a.get("type") in DECISION_TICK_TYPES and int(a["p"]) in (0, 1):
            t = int(a["tick"]) - off
            if 0 <= t <= end:
                out.add((t, int(a["p"])))
    extra: list[int] = []
    for r in rec.get("rounds") or []:
        s = (r.get("start") or [None])[0]
        if s is not None:
            extra.append(int(s) - off + 1)
    if every_payout:
        extra += [t + 1 for t in _payout_ticks(rec, end)]
    extra += [int(e["first_spawn"]) - off for e in _rushes(rec)]
    for t in extra:
        if 0 <= t <= end:
            out.update({(t, 0), (t, 1)})
    return sorted(out)


# ------------------------------------------------------------------------------------------------------------------
# rows
# ------------------------------------------------------------------------------------------------------------------

def _r2(x: Any) -> float | None:
    return None if x is None else round(float(x), 2)


def _board(ms: "MatchState", side: int) -> list[list[Any]]:
    out = []
    for t in ms.sides[side].towers.values():
        if t.kind != "tower":
            continue
        out.append([t.type_name, int(t.p1), int(t.p2), _r2(t.x), _r2(t.y), t.targeting, int(t.id)])
    return out


def _powers(ms: "MatchState", gd: "GameData", p: int) -> list[list[Any]]:
    from bloonsim.match.observation import _power_views

    try:
        return [[v.power, int(v.uses_left), _r2(v.ready_in)] for v in _power_views(ms, gd, p)]
    except Exception:  # noqa: BLE001 - a power the data cannot price
        return []


def _abilities(ms: "MatchState", gd: "GameData", side: int) -> list[list[Any]]:
    from bloonsim.engine import abilities

    out = []
    for t in ms.sides[side].towers.values():
        if t.kind != "tower":
            continue
        try:
            st = abilities.ability_status(ms, gd, t)
        except Exception:  # noqa: BLE001 - not implemented for this tower
            continue
        out += [[int(t.id), int(s), _r2(v)] for s, v in st]
    return out


def _queue(ms: "MatchState", side: int) -> list[list[Any]]:
    return [[int(getattr(w, "queued_tick", -1)), w.bloonset, bool(w.camo), bool(w.regrow), int(w.remaining_count)]
            for w in ms.sides[side].spawner.send_queue]


def _in_flight(ms: "MatchState", gd: "GameData", player: int) -> list[list[Any]]:
    out = []
    for m in ms.network:
        if m.kind != "sent_wave":
            continue
        bs = m.payload.get("bloonset")
        try:
            n = int(gd.send(str(bs)).quantity)
        except Exception:  # noqa: BLE001 - unknown set
            n = 0
        out.append([int(m.posted_tick), bs, bool(m.payload.get("camo")), bool(m.payload.get("regrow")), n,
                    "on_them" if int(m.sender) == int(player) else "on_me"])
    return out


def _eco(ms: "MatchState", side: int) -> list[tuple[int, str, int, int]]:
    return [(int(t.id), t.type_name, int(t.p1), int(t.p2)) for t in ms.sides[side].towers.values()
            if t.kind == "tower" and t.type_name in ECO_TOWERS]


def _farm_parts(gd: "GameData", eco: Sequence[tuple[int, str, int, int]], share: float | None) -> tuple[float, float]:
    """(farm_rate, banana_value) of one side's eco towers (module docstring)."""
    from bloonsim.economy import ledger as econ
    from bloonsim.replay.record import banana_drop

    farms = [(t, a, b) for _i, t, a, b in eco]
    rate = float(econ.farm_rate(gd, farms))
    loose = sum(banana_drop(gd, t, a, b)[1] for t, a, b in farms)
    s = 1.0 if share is None else float(share)
    return rate, (rate - loose) + loose * s


def _share(bananas: dict[str, Any], side: int, rnd: int) -> float | None:
    row = (bananas.get(str(side)) or {}).get(str(int(rnd)))
    return None if not row else row[2]


class _Ctx:
    """Per-match row context: the record's actions per player, rushes, bananas, bank ledgers."""

    def __init__(self, rec: dict[str, Any], gd: "GameData") -> None:
        from bloonsim.economy.ledger import BankLedger
        from bloonsim.replay.record import banana_table

        self.rec, self.gd = rec, gd
        self.off = _off(rec)
        self.rushes = _rushes(rec)
        self.bananas = rec.get("bananas") if rec.get("bananas") is not None else banana_table(rec, gd)
        self.ledgers = (BankLedger(), BankLedger())
        self.ledger_tick = -1
        acts = sorted((a for a in rec.get("actions") or [] if a.get("type") in DECISION_TICK_TYPES),
                      key=lambda a: (int(a["tick"]), int(a["p"])))
        self.next: list[list[tuple[int, str, str]]] = [[], []]
        for a in acts:
            p = int(a["p"])
            if p in (0, 1):
                self.next[p].append((int(a["tick"]) - self.off, str(a["type"]), action_class(a, self.rushes)))
        self.next_ticks = [[x[0] for x in self.next[p]] for p in (0, 1)]
        self.native: dict[int, str | None] = {}

    def next_of(self, player: int, tick: int) -> dict[str, Any]:
        i = bisect.bisect_left(self.next_ticks[player], int(tick))
        if i >= len(self.next[player]):
            return {"type": None, "tick": None, "class": "none"}
        t, typ, cls = self.next[player][i]
        return {"type": typ, "tick": t, "class": cls}

    def rush_of(self, player: int, tick: int) -> dict[str, Any] | None:
        best = None
        for e in self.rushes:
            if int(player) not in (int(e["sender"]), int(e["defender"])):
                continue
            if int(e["tick"]) - self.off <= tick <= int(e["window_end"]) - self.off:
                best = e
        if best is None:
            return None
        return {"family": best["family"], "cost": _r2(best["cost"]), "sender": int(best["sender"]),
                "first_spawn": int(best["first_spawn"]) - self.off, "window_end": int(best["window_end"]) - self.off,
                "lives_lost": best["lives_lost"], "died": bool(best["died"]),
                "reaction_delay": best["reaction_delay"]}

    def update_banks(self, ms: "MatchState", tick: int) -> None:
        if tick == self.ledger_tick:
            return
        self.ledger_tick = tick
        rnd = int(ms.round.current)
        for s in (0, 1):
            self.ledgers[s].update(self.gd, _eco(ms, s), rnd)

    def native_of(self, ms: "MatchState", tick: int) -> str | None:
        if tick not in self.native:
            from bloonsim.trace.humanpos import FORK_CONFIG, native_reason

            cfg = ms.config
            try:
                # the participant view propos.fork_base forks: FORK_CONFIG and auto-collect off
                ms.config = dataclasses.replace(cfg, **FORK_CONFIG, unknowns=dataclasses.replace(
                    cfg.unknowns, assist_auto_collect=False))
                self.native[tick] = native_reason(ms, self.gd)
            finally:
                ms.config = cfg
        return self.native[tick]


def _state_row(ctx: _Ctx, ms: "MatchState", tick: int, player: int) -> dict[str, Any]:
    """Every row field the state gives (``fidelity`` is filled after the replay)."""
    rec, gd = ctx.rec, ctx.gd
    me, them = int(player), 1 - int(player)
    ctx.update_banks(ms, tick)
    rnd = int(ms.round.current)
    eco = (_eco(ms, me), _eco(ms, them))
    fr_me = _farm_parts(gd, eco[0], _share(ctx.bananas, me, rnd))
    fr_them = _farm_parts(gd, eco[1], _share(ctx.bananas, them, rnd))
    led = ctx.ledgers

    def bank(s: int) -> list[list[Any]]:
        return [[int(t), _r2(b)] for t, b in sorted(led[s].balances.items())]

    P = ms.players
    return {
        "type": "position", "match_id": rec["match_id"], "tick": int(tick), "frame": int(tick) + ctx.off,
        "round": rnd, "player": me, "map": rec.get("map"), "side": (rec.get("sides") or ["left", "right"])[me],
        "boards": {"me": _board(ms, me), "them": _board(ms, them)},
        "cash": {"me": _r2(P[me].cash), "them": _r2(P[them].cash)},
        "income": {"me": _r2(P[me].income), "them": _r2(P[them].income)},
        "lives": {"me": int(P[me].lives), "them": int(P[them].lives)},
        "bank": {"me": bank(me), "them": bank(them)},
        "farm_rate": {"me": _r2(fr_me[0]), "them": _r2(fr_them[0])},
        "banana_value": {"me": _r2(fr_me[1]), "them": _r2(fr_them[1])},
        "sends": {"on_me": _queue(ms, me), "on_them": _queue(ms, them), "in_flight": _in_flight(ms, gd, me)},
        "powers": {"me": _powers(ms, gd, me), "them": _powers(ms, gd, them)},
        "abilities": {"me": _abilities(ms, gd, me), "them": _abilities(ms, gd, them)},
        "next": ctx.next_of(me, tick),
        "rush": ctx.rush_of(me, tick),
        "fidelity": None,
        "native": ctx.native_of(ms, tick),
    }


def row_at(rec: dict[str, Any], recon: "propos.Recon", tick: int, player: int, gd: "GameData") -> dict:
    """One row (module docstring) from a replay that kept its states (``propos.replay_record`` without
    ``on_state``). The bank model starts at this state (no board history)."""
    from bloonsim.trace import propos as PP

    ms = recon.states[int(tick)]
    row = _state_row(_Ctx(rec, gd), ms, int(tick), int(player))
    f = PP.fidelity(rec, recon, int(tick))
    row["fidelity"] = {"ok": bool(f["ok"]), "reasons": list(f["reasons"])}
    return row


# ------------------------------------------------------------------------------------------------------------------
# calibration forks
# ------------------------------------------------------------------------------------------------------------------

def _band(rnd: int) -> str:
    from bloonsim.trace import dataset_tables as DT

    for lo, hi in DT.ROUND_BUCKETS:
        if lo <= int(rnd) <= hi:
            return f"{lo}-{hi}"
    return f"{DT.ROUND_BUCKETS[0][0]}-{DT.ROUND_BUCKETS[0][1]}"


def _frozen_fork(ms: "MatchState", gd: "GameData", defender: int, plan: Any, end_tick: int) -> dict[str, Any]:
    """The native fork of ``plan`` (None: no rush) against the frozen defender from ``ms`` to ``end_tick``:
    {"leak", "verdict", "end", "error"}."""
    from bloonsim.fork.killfinder import KillFinder
    from bloonsim.trace.propos import fork_base

    try:
        fs = fork_base(ms)
        cash = float(fs.players[1 - defender].cash)
        if plan is not None:
            cash = max(cash, float(plan.cost) + 1.0)
        kf = KillFinder(fs, int(defender), gd, sim_s=max(1.0, (int(end_tick) - int(ms.tick)) / 60.0),
                        reactions=(), attacker_cash=cash, pro_responses=None, burst_window=None)
        try:
            f = kf.run(plan, (), end_tick=int(end_tick))
        finally:
            kf.close()
    except Exception as e:  # noqa: BLE001 - an unforkable state is a row with the reason
        return {"leak": None, "verdict": "error", "end": None, "error": f"{type(e).__name__}: {e}"[:200]}
    err = "" if f.verdict != "error" else str(getattr(f, "note", "") or "fork error")[:200]
    return {"leak": None if f.verdict == "error" else int(f.lives_taken), "verdict": str(f.verdict),
            "end": int(f.end_tick), "error": err}


class _Calib:
    """The calibration fork points of one match (module docstring) and their rows."""

    def __init__(self, rec: dict[str, Any], gd: "GameData", *, skip_defenders: Iterable[int] = ()) -> None:
        from bloonsim.trace import dataset_tables as DT
        from bloonsim.trace import humanpos as H

        self.rec, self.gd = rec, gd
        skip = {int(s) for s in skip_defenders}
        off = _off(rec)
        self.points: dict[int, list[dict[str, Any]]] = {}
        for e in H.find_events(rec):
            if e["event"] != "rush" or not e.get("sends") or e.get("d5") is None or int(e["defender"]) in skip:
                continue
            d5 = e["d5"]
            pt = {"kind": "rush", "id": e["id"], "tick": int(e["tick"]), "end": int(d5["window_end"]),
                  "attacker": int(e["attacker"]), "defender": int(e["defender"]), "round": int(e["round"]),
                  "family": e["family"], "cost": _r2(e["cost"]), "real": d5["lives_lost"], "died": bool(d5["died"]),
                  "event": e}
            self.points.setdefault(pt["tick"], []).append(pt)
        starts = sorted((int(r["round"]), int(r["start"][0]) - off) for r in rec.get("rounds") or []
                        if (r.get("start") or [None])[0] is not None)
        sends = {p: sorted(int(s["tick"]) - off for s in rec.get("sends") or [] if int(s["p"]) == p) for p in (0, 1)}
        for (r, s0), (_r1, s1) in zip(starts, starts[1:]):
            for d in (0, 1):
                if d in skip:
                    continue
                a = 1 - d
                lo = bisect.bisect_left(sends[a], s0 - NATURAL_QUIET_TICKS)
                if lo < len(sends[a]) and sends[a][lo] <= s1:
                    continue  # sends against this field: not a natural round
                lv = rec["lives"][str(d)]
                before = DT._lives_at(lv, s0 + off)
                after = DT._min_lives(lv, s0 + off, s1 + off)
                if before is None or after is None:
                    continue
                pt = {"kind": "natural", "id": f"natural{r:02d}p{d}", "tick": s0 + 1, "end": s1,
                      "attacker": a, "defender": d, "round": r, "family": "natural", "cost": 0.0,
                      "real": int(before) - int(after), "died": int(after) <= 0, "event": None}
                self.points.setdefault(pt["tick"], []).append(pt)
        self.rows: list[dict[str, Any]] = []

    def ticks(self) -> list[int]:
        return sorted(self.points)

    def at(self, ms: "MatchState", tick: int) -> None:
        from bloonsim.trace import humanpos as H
        from bloonsim.trace.propos import fill_waves

        for pt in self.points.get(int(tick), ()):
            plan = None
            if pt["event"] is not None:
                ev = pt["event"]
                try:
                    plan = H.recorded_plan({**ev, "sends": fill_waves(ev.get("sends") or [], self.gd)}, ms, self.gd)
                except Exception as e:  # noqa: BLE001
                    self.rows.append(self._row(pt, {"leak": None, "verdict": "error", "end": None,
                                                    "error": f"plan: {type(e).__name__}: {e}"[:200]}))
                    continue
            self.rows.append(self._row(pt, _frozen_fork(ms, self.gd, pt["defender"], plan, pt["end"])))

    def _row(self, pt: dict[str, Any], fork: dict[str, Any]) -> dict[str, Any]:
        return {"type": "calib", "match_id": self.rec["match_id"], "kind": pt["kind"], "id": pt["id"],
                "tick": pt["tick"], "end_tick": pt["end"], "attacker": pt["attacker"], "defender": pt["defender"],
                "round": pt["round"], "band": _band(pt["round"]), "family": pt["family"], "cost": pt["cost"],
                "real": pt["real"], "died": pt["died"], "fork_kill": fork["leak"], "verdict": fork["verdict"],
                "fork_end": fork["end"], "error": fork["error"], "fork_survive": None, "fidelity_ok": None}

    def finish(self, rec: dict[str, Any], recon: "propos.Recon", fid: dict[int, dict[str, Any]]) -> None:
        """The survive-side leak (the replay's own leaked lives over the window, capped at the lives before) and
        the fidelity of the fork tick."""
        from bloonsim.trace import dataset_tables as DT

        lk = recon.leaked
        off = _off(rec)
        for row in self.rows:
            t0, t1 = int(row["tick"]), int(row["end_tick"])
            d = int(row["defender"])
            if t0 < len(lk) and t1 < len(lk):
                before = DT._lives_at(rec["lives"][str(d)], t0 + off) or 0
                row["fork_survive"] = min(int(before), max(0, int(lk[t1][d]) - int(lk[t0][d])))
            f = fid.get(t0)
            row["fidelity_ok"] = None if f is None else bool(f["ok"])


# ------------------------------------------------------------------------------------------------------------------
# one match
# ------------------------------------------------------------------------------------------------------------------

def _dumps(o: Any) -> str:
    from bloonsim.trace.propos import _json

    return json.dumps(o, sort_keys=True, separators=(",", ":"), default=_json)


def seedless(rec: dict[str, Any], actions: Sequence["TimedAction"]) -> tuple[dict[str, Any], list["TimedAction"]]:
    """[seeds] The record and inputs without the v6 seeds (the "seeds off" replay of the report)."""
    from bloonsim.replay.record import strip_seeds

    r = dict(rec)
    if r.get("host_schedule") is not None:
        r["host_schedule"] = [list(row[:3]) for row in r["host_schedule"]]
    return r, strip_seeds(actions)


def first_divergence(ticks: Iterable[int], fid: dict[int, dict[str, Any]]) -> int | None:
    for t in sorted(set(ticks)):
        f = fid.get(t)
        if f is not None and not f["ok"]:
            return int(t)
    return None


def _fidelities(rec: dict[str, Any], recon: "propos.Recon", ticks: Iterable[int]) -> dict[int, dict[str, Any]]:
    from bloonsim.trace import propos as PP

    return {t: PP.fidelity(rec, recon, t) for t in sorted(set(ticks))}


#: [base-replay] the positions are read from the league's base game of the record (``propos.replay_base``: the replay
#: the validity base games and ``tools/probe_diverge.py`` use); False: the resync spectator replay of 2026-11-06
#: (``propos.replay_record(resync=True)``: mirror SetCash / SetLives, auto-collect, the Python engine)
BASE_REPLAY = True


def replay(rec: dict[str, Any], actions: Sequence["TimedAction"] | None, gd: "GameData", want: Iterable[int], *,
           on_state: Any = None, until: int | None = None, dataset: Any = None,
           base: bool | None = None) -> "propos.Recon":
    """[base-replay] The one replay of a record the positions, the calibration forks (``tools/proof.py``) and the
    takeover positions read their states from: ``propos.replay_base`` (``base``, default :data:`BASE_REPLAY`;
    ``actions`` unused) or the resync replay of ``actions`` (the replay a positions folder was built with is its index
    entries' ``replay``: :func:`replay_of`)."""
    from bloonsim.trace import propos as PP

    if BASE_REPLAY if base is None else base:
        return PP.replay_base(rec, gd, want, dataset=dataset, on_state=on_state, until=until)
    if actions is None:
        raise ValueError("the resync replay needs the record's inputs")
    return PP.replay_record(rec, actions, gd, want, resync=True, on_state=on_state, until=until)


def replay_of(entry: dict[str, Any] | None) -> bool:
    """[base-replay] Whether a positions index entry was built on the base replay (an entry without ``replay``: the
    resync replay, every folder built before 2026-11-13)."""
    return (entry or {}).get("replay") == "base"


def aimed_slots(rec: dict[str, Any]) -> list[int]:
    """[pool-roles] The slots whose loadout holds a tower of ``paths.POOL_EXCLUDE_TOWERS_AS_OPPONENT`` (the simulator's
    replay of that seat's own play is not trusted: its rows are marked ``aimed``, no calibration point defends it)."""
    from bloonsim.league import paths
    from bloonsim.league.pool import record_towers

    ban = set(paths.POOL_EXCLUDE_TOWERS_AS_OPPONENT)
    return [s for s in (0, 1) if any(t in ban for t in record_towers(rec, s))]


def build_match(rec: dict[str, Any], actions: list["TimedAction"], gd: "GameData", *, out: Path,
                every_payout: bool = True, report: bool = False, calib: bool = True,
                dataset: Any = None) -> dict[str, Any]:
    """Replay one record, write ``out/<match_id>.jsonl`` (header + rows, sorted keys: a rebuild is byte-identical)
    and ``out/calib/<match_id>.jsonl``; returns its ``_index.json`` entry. ``report``: also the seeds-off replay's
    first divergence (the resync replay). ``dataset``: the records' dataset ([base-replay])."""
    from bloonsim.trace import propos as PP

    t_wall = time.perf_counter()
    out = Path(out)
    keys = decision_ticks(rec, every_payout=every_payout)
    by_tick: dict[int, list[int]] = {}
    for t, p in keys:
        by_tick.setdefault(t, []).append(p)
    ctx = _Ctx(rec, gd)
    aimed = aimed_slots(rec)
    cal = _Calib(rec, gd, skip_defenders=aimed) if calib else None
    cal_ticks = set(cal.ticks()) if cal is not None else set()
    rows: list[dict[str, Any]] = []

    def on_state(t: int, ms: "MatchState") -> None:
        for p in by_tick.get(t, ()):
            rows.append(_state_row(ctx, ms, t, p))
        if cal is not None and t in cal_ticks:
            cal.at(ms, t)

    want = sorted(set(by_tick) | cal_ticks)
    # the replay runs on to the last calibration window's end (the survive side reads its leaks there)
    ends = [int(p["end"]) for ps in cal.points.values() for p in ps] if cal is not None else []
    until = min(max(want + ends + [0]), max(want + [_last_tick(rec)]))
    recon = replay(rec, actions, gd, want, on_state=on_state, until=until, dataset=dataset)
    fid = _fidelities(rec, recon, want)
    for row in rows:
        f = fid[row["tick"]]
        row["fidelity"] = {"ok": bool(f["ok"]), "reasons": list(f["reasons"])}
        if recon.local_lives:
            # [local-lives] the cumulative lives difference (sim - record) at the last sample, the row's player and
            # the other: a field, not a failure
            dv = f.get("deviation") or {}
            row["lives_drift"] = (dv.get(str(row["player"])) or {}).get("lives_drift")
            row["lives_drift_them"] = (dv.get(str(1 - int(row["player"]))) or {}).get("lives_drift")
        if int(row["player"]) in aimed:
            row["aimed"] = True
    if cal is not None:
        cal.finish(rec, recon, fid)
    seeds = "on" if any(getattr(a.action, "rng_state", None) is not None for a in actions) else "off"
    header = {"type": "header", "schema": SCHEMA, "version": SCHEMA_VERSION, "match_id": rec["match_id"],
              "map": rec.get("map"), "room": (rec.get("room") or {}).get("name"), "kind": rec.get("kind"),
              "extractor_version": rec.get("extractor_version"), "seeds": seeds,
              "players": [{"slot": p.get("slot"), "towers": p.get("towers"), "powers": p.get("powers")}
                          for p in rec.get("players") or []],
              "result": rec.get("result"), "rows": len(rows), "sim_end": int(recon.end_tick),
              "sim_result": recon.result}
    out.mkdir(parents=True, exist_ok=True)
    with open(out / f"{rec['match_id']}.jsonl", "w", encoding="utf-8") as fh:
        fh.write(_dumps(header) + "\n")
        for row in rows:
            fh.write(_dumps(row) + "\n")
    if cal is not None:
        (out / CALIB_DIR).mkdir(parents=True, exist_ok=True)
        with open(out / CALIB_DIR / f"{rec['match_id']}.jsonl", "w", encoding="utf-8") as fh:
            for row in sorted(cal.rows, key=lambda r: (r["tick"], r["id"])):
                fh.write(_dumps(row) + "\n")
    ok_by_band: dict[str, list[int]] = {}
    for row in rows:
        b = ok_by_band.setdefault(_band(max(1, row["round"])), [0, 0])
        b[0] += int(row["fidelity"]["ok"])
        b[1] += 1
    entry = {"match_id": rec["match_id"], "map": rec.get("map"), "room": (rec.get("room") or {}).get("name"),
             "rows": len(rows), "fidelity_ok_rows": sum(1 for r in rows if r["fidelity"]["ok"]),
             # [base-replay] the decision rows of the record (a participant replay that ends before the record does
             # not reach the later ones: ``rows`` < ``rows_wanted``)
             "rows_wanted": len(keys),
             "first_divergence_tick": first_divergence(by_tick, fid), "seeds": seeds,
             "extractor_version": rec.get("extractor_version"),
             "ok_by_band": ok_by_band, "sim_end": int(recon.end_tick), "last_tick": _last_tick(rec),
             "calib_rows": len(cal.rows) if cal is not None else 0, "replay_s": round(recon.wall_s, 2),
             "replay": "base" if BASE_REPLAY else "resync", "aimed_slots": aimed, "sim_result": recon.result}
    if report:
        r_off, a_off = seedless(rec, actions)
        rc_off = PP.replay_record(r_off, a_off, gd, sorted(by_tick), resync=True, on_state=lambda t, ms: None)
        fid_off = _fidelities(r_off, rc_off, by_tick)
        entry["first_divergence_tick_off"] = first_divergence(by_tick, fid_off)
        entry["fidelity_ok_rows_off"] = sum(1 for t, _p in keys if fid_off[t]["ok"])
    entry["wall_s"] = round(time.perf_counter() - t_wall, 2)
    return entry


# ------------------------------------------------------------------------------------------------------------------
# reading
# ------------------------------------------------------------------------------------------------------------------

def iter_rows(path: Path) -> Iterator[dict]:
    """The position rows of one match file (the header skipped)."""
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            if not raw.strip():
                continue
            d = json.loads(raw)
            if d.get("type") == "position":
                yield d


def read_header(path: Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        first = fh.readline()
    return json.loads(first) if first.strip() else {}


def load_index(root: Path) -> dict[str, dict]:
    p = Path(root) / INDEX
    if not p.is_file():
        return {}
    return dict(json.loads(p.read_text(encoding="utf-8")).get("matches") or {})


def write_index(root: Path, entries: dict[str, dict], *, meta: dict[str, Any] | None = None) -> Path:
    p = Path(root) / INDEX
    p.parent.mkdir(parents=True, exist_ok=True)
    doc = {"schema": SCHEMA + "-index", "version": SCHEMA_VERSION, **(meta or {}),
           "matches": {k: entries[k] for k in sorted(entries)}}
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(p)
    return p


def iter_calib(root: Path) -> Iterator[dict]:
    d = Path(root) / CALIB_DIR
    if not d.is_dir():
        return
    for f in sorted(d.glob("*.jsonl")):
        with open(f, encoding="utf-8") as fh:
            for raw in fh:
                if raw.strip():
                    yield json.loads(raw)


def _median(xs: Sequence[float]) -> float | None:
    xs = sorted(xs)
    if not xs:
        return None
    n = len(xs)
    return float(xs[n // 2]) if n % 2 else 0.5 * (xs[n // 2 - 1] + xs[n // 2])


def fidelity_report(entries: dict[str, dict]) -> str:
    """``fidelity.md``: per match rows, high-fidelity share and the first-divergence tick with seeds on / off; the
    totals and per round band shares."""
    es = [entries[k] for k in sorted(entries)]
    rows = sum(e["rows"] for e in es)
    ok = sum(e["fidelity_ok_rows"] for e in es)
    on = [e["first_divergence_tick"] for e in es]
    off = [e.get("first_divergence_tick_off") for e in es if "first_divergence_tick_off" in e]

    def med(xs: list[Any]) -> str:
        # a match that never diverged counts at its last tick (its divergence is past the record)
        m = _median([float(x) for x in xs if x is not None])
        return "-" if m is None else f"{m:.0f}"

    on_full = [e["first_divergence_tick"] if e["first_divergence_tick"] is not None else e.get("last_tick")
               for e in es]
    off_full = [e["first_divergence_tick_off"] if e.get("first_divergence_tick_off") is not None
                else e.get("last_tick") for e in es if "first_divergence_tick_off" in e]
    bands: dict[str, list[int]] = {}
    for e in es:
        for b, (k, n) in (e.get("ok_by_band") or {}).items():
            x = bands.setdefault(b, [0, 0])
            x[0] += k
            x[1] += n
    lines = ["# Positions v6: fidelity and first divergence", "",
             f"Built by `tools/build_positions.py --report` over {len(es)} matches ({rows} rows).", "",
             f"* high-fidelity rows: {ok} / {rows} = {100.0 * ok / max(1, rows):.1f} %",
             f"* first-divergence tick, median over the matches that diverged: seeds on {med(on)} "
             f"({sum(1 for x in on if x is not None)} diverged), seeds off {med(off)} "
             f"({sum(1 for x in off if x is not None)} of {len(off)} diverged)",
             f"* same, a match that never diverged counted at its last tick: seeds on {med(on_full)}, "
             f"seeds off {med(off_full)}"]
    if off:
        ok_off = sum(e.get("fidelity_ok_rows_off", 0) for e in es if "first_divergence_tick_off" in e)
        rows_off = sum(e["rows"] for e in es if "first_divergence_tick_off" in e)
        lines.append(f"* high-fidelity rows with seeds off: {ok_off} / {rows_off} = "
                     f"{100.0 * ok_off / max(1, rows_off):.1f} %")
        later = sum(1 for e in es if "first_divergence_tick_off" in e
                    and (e["first_divergence_tick"] or 10 ** 9) > (e["first_divergence_tick_off"] or 10 ** 9))
        earlier = sum(1 for e in es if "first_divergence_tick_off" in e
                      and (e["first_divergence_tick"] or 10 ** 9) < (e["first_divergence_tick_off"] or 10 ** 9))
        lines.append(f"* seeds moved the first divergence later in {later} matches, earlier in {earlier}")
    lines += ["", "| round band | rows | high-fidelity |", "|---|---|---|"]
    for b in sorted(bands, key=lambda s: int(s.split("-")[0])):
        k, n = bands[b]
        lines.append(f"| {b} | {n} | {100.0 * k / max(1, n):.1f} % |")
    lines += ["", "| match | map | room | rows | high-fidelity | first divergence (on) | (off) | wall s |",
              "|---|---|---|---|---|---|---|---|"]
    for e in es:
        lines.append(f"| {e['match_id']} | {e.get('map')} | {e.get('room')} | {e['rows']} | "
                     f"{100.0 * e['fidelity_ok_rows'] / max(1, e['rows']):.0f} % | {e['first_divergence_tick']} | "
                     f"{e.get('first_divergence_tick_off', '-')} | {e.get('wall_s')} |")
    return "\n".join(lines) + "\n"
