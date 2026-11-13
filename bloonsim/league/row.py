"""The league's game row (``docs/league/DESIGN.md`` §3): one JSON line per game in ``games/<version id>/<tier>.jsonl``.

* :class:`Sampler`: called every 60 ticks by the game loop (and once at the end) with the exported ``MatchState``;
  reads the events since its previous call and keeps one per-round row per round (the last sample of the round wins)
  plus the event counts of the row's ``counts``.
* :class:`ForecastSink`: the bot's decision-log sink. It writes the full log to a file (kept by the game for a loss
  or a crash) and keeps one ``fc`` row per ``tables/1`` record.
* :func:`build_row`: the row; :func:`append_row` (one ``O_APPEND`` write per row, so concurrent games never interleave
  lines); :func:`read_rows`.

Per-round row (both seats, ``b_`` the bot, ``o_`` the opponent): ``r``, ``tick``, ``<s>lives``, ``<s>cash``,
``<s>income``, ``<s>farms`` (BananaFarm count), ``<s>farm_tiers`` (their tier sum), ``<s>def_value``
(``reference.board_value``: game-data prices of the non-eco towers), ``<s>towers``, ``<s>upgrades`` (tiers bought over
all towers), ``<s>sent`` (cash paid for sends this round, ``SEND_PURCHASED``), ``<s>eco_sent`` (the part with an
income change above 0), ``<s>lost`` (lives lost this round, ``LIVES_LOST``), ``<s>banks`` (towers holding a bank),
``<s>withdrawn`` (cash withdrawn from banks this round, ``BANK_WITHDRAWN``). Towers are
``trace.diff.listed_sim_towers`` of kind ``tower`` (sub-towers and placed powers left out). An event's round is the
round of the last ``ROUND_STARTED`` before it.

Event payloads read (``match/events.py`` emitters): ``SEND_PURCHASED`` (player = sender; ``cost``,
``income_change``), ``LIVES_LOST`` (``amount``), ``BANK_WITHDRAWN`` (``amount``), ``TOWER_PLACED`` (``tower_id``,
``type``, ``x``, ``y``), ``TOWER_SOLD`` (``tower_id``, ``type``, ``value``; ``sacrificed`` for a sacrifice, not a
sale), ``COLLECTED`` (player = the pickup's owner), ``COLLECTABLE_EXPIRED`` (``value``), ``ROUND_STARTED``
(``round``; player None).
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SCHEMA = "league-game/1"
#: a re-buy: a placement within this many px of a tower of the same type sold earlier in the game
REBUY_PX = 30.0
FARM = "BananaFarm"
#: the per-round fields of each seat (prefixed ``b_`` / ``o_``)
SEAT_FIELDS = ("lives", "cash", "income", "farms", "farm_tiers", "def_value", "towers", "upgrades", "sent",
               "eco_sent", "lost", "banks", "withdrawn")
#: the ``fc`` row's fields, in order
FC_FIELDS = ("tick", "round", "lives_bot", "lives_opp", "cash", "p_death_now", "p_death_1", "p_death_2", "kind",
             "how", "id", "held", "p_kill", "kill_frac", "cost")


def _kind(e: Any) -> str:
    k = getattr(e, "kind", "")
    return str(getattr(k, "value", k))


def _r(x: Any, nd: int = 2) -> Any:
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, nd) if math.isfinite(v) else None


class Sampler:
    """Per-round rows and event counts of one game (module docstring). ``bot``: the bot's slot; ``gd``: the game's
    GameData (defence value prices)."""

    def __init__(self, gd: Any, bot: int) -> None:
        self.gd = gd
        self.bot = int(bot)
        self._ev_i = 0
        self._round = 0
        #: round -> slot -> accumulated event fields of that round
        self._acc: dict[int, list[dict[str, float]]] = {}
        #: round -> the state part of its last sample
        self._rows: dict[int, dict[str, Any]] = {}
        self.samples = 0
        # bot event counts
        self._placed: dict[int, tuple[str, float, float]] = {}
        self._sold: list[tuple[str, float, float]] = []
        self.sells = 0
        self.rebuys = 0
        self.bananas_collected = 0
        self.bananas_missed = 0
        self.banana_value_missed = 0.0

    # ---- events ----
    def _bucket(self, slot: int) -> dict[str, float]:
        per = self._acc.get(self._round)
        if per is None:
            per = self._acc[self._round] = [{"sent": 0.0, "eco_sent": 0.0, "lost": 0.0, "withdrawn": 0.0}
                                            for _ in (0, 1)]
        return per[slot]

    def _event(self, e: Any) -> None:
        k = _kind(e)
        d = getattr(e, "data", None) or {}
        p = getattr(e, "player", None)
        if k == "round_started":
            if p is None and d.get("round") is not None:
                self._round = int(d["round"])
            return
        if p not in (0, 1):
            return
        p = int(p)
        if k == "send_purchased":
            cost = float(d.get("cost") or 0.0)
            b = self._bucket(p)
            b["sent"] += cost
            if float(d.get("income_change") or 0.0) > 0:
                b["eco_sent"] += cost
        elif k == "lives_lost":
            self._bucket(p)["lost"] += float(d.get("amount") or 0)
        elif k == "bank_withdrawn":
            self._bucket(p)["withdrawn"] += float(d.get("amount") or 0.0)
        if p != self.bot:
            return
        if k == "tower_placed":
            typ, x, y = str(d.get("type")), d.get("x"), d.get("y")
            if x is not None and y is not None:
                x, y = float(x), float(y)
                if any(t == typ and math.hypot(x - sx, y - sy) <= REBUY_PX for t, sx, sy in self._sold):
                    self.rebuys += 1
                if d.get("tower_id") is not None:
                    self._placed[int(d["tower_id"])] = (typ, x, y)
        elif k == "tower_sold":
            if d.get("sacrificed"):
                return
            self.sells += 1
            tid = d.get("tower_id")
            spot = self._placed.get(int(tid)) if tid is not None else None
            if spot is not None:
                self._sold.append(spot)
        elif k == "collected":
            self.bananas_collected += 1
        elif k == "collectable_expired":
            self.bananas_missed += 1
            self.banana_value_missed += float(d.get("value") or 0.0)

    # ---- state ----
    def _seat(self, ms: Any, slot: int) -> dict[str, Any]:
        from bloonsim.league.reference import board_value
        from bloonsim.trace.diff import listed_sim_towers

        pl = ms.players[slot]
        towers = [t for t in listed_sim_towers(ms.sides[slot]) if getattr(t, "kind", "tower") == "tower"]
        farms = [t for t in towers if t.type_name == FARM]
        return {"lives": int(pl.lives), "cash": _r(pl.cash, 1), "income": _r(pl.income, 1), "farms": len(farms),
                "farm_tiers": sum(len(t.upgrade_seq) for t in farms),
                "def_value": _r(board_value(self.gd, [(t.type_name, t.p1, t.p2) for t in towers]), 1),
                "towers": len(towers), "upgrades": sum(len(t.upgrade_seq) for t in towers),
                "banks": sum(1 for t in towers if getattr(t, "bank", None) is not None)}

    def sample(self, ms: Any) -> None:
        """Read the events since the previous call and take the state of both seats as the current round's row."""
        evs = ms.events.events
        for e in evs[self._ev_i:]:
            self._event(e)
        self._ev_i = len(evs)
        rnd = int(ms.round.current or 0)
        self._rows[rnd] = {"tick": int(ms.tick), "seats": [self._seat(ms, 0), self._seat(ms, 1)]}
        self.samples += 1

    def rounds(self) -> list[dict[str, Any]]:
        """The per-round rows (rounds with a sample), in round order."""
        out = []
        b, o = self.bot, 1 - self.bot
        zero = {"sent": 0.0, "eco_sent": 0.0, "lost": 0.0, "withdrawn": 0.0}
        for rnd in sorted(self._rows):
            st = self._rows[rnd]
            acc = self._acc.get(rnd) or [zero, zero]
            row: dict[str, Any] = {"r": rnd, "tick": st["tick"]}
            for pre, slot in (("b_", b), ("o_", o)):
                seat = dict(st["seats"][slot])
                seat.update({k: _r(v, 1) for k, v in acc[slot].items()})
                seat["lost"] = int(acc[slot]["lost"])
                for f in SEAT_FIELDS:
                    row[pre + f] = seat.get(f)
            out.append(row)
        return out

    def counts(self) -> dict[str, Any]:
        """The bot's event counts of the row's ``counts``."""
        return {"sells": self.sells, "rebuys": self.rebuys, "bananas_collected": self.bananas_collected,
                "bananas_missed": self.bananas_missed, "banana_value_missed": _r(self.banana_value_missed, 1)}


# ------------------------------------------------------------------------------------------------------------------
def _horizon(hold: Mapping[str, Any] | None, h: str) -> Any:
    if not hold:
        return None
    by = hold.get("p_death_by_horizon") or {}
    return _r(by.get(h), 4)


def fc_row(rec: Mapping[str, Any]) -> list[Any]:
    """One ``fc`` row of a ``tables/1`` record (:data:`FC_FIELDS`)."""
    lives = list(rec.get("lives") or [None, None]) + [None, None]
    hold = rec.get("hold") or None
    d = rec.get("decision") or {}
    p3 = d.get("p3") or {}
    fr = p3.get("kill_fracs")
    kill_frac = _r(min(fr), 3) if isinstance(fr, list) and fr else None
    return [rec.get("tick"), rec.get("round"), lives[0], lives[1], _r(rec.get("cash"), 1),
            _horizon(hold, "now"), _horizon(hold, "+1"), _horizon(hold, "+2"),
            d.get("kind"), d.get("how"), d.get("id"), rec.get("held_back"),
            _r(p3.get("p_kill"), 4) if "p_kill" in p3 else None, kill_frac,
            _r(d.get("cost"), 1) if d else None]


class ForecastSink:
    """The bot's decision-log sink (module docstring): every record to ``path`` (``.jsonl`` / ``.jsonl.gz``; None:
    no file), and an ``fc`` row per ``tables/1`` record in :attr:`fc`. ``close`` is idempotent."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = None if path is None else Path(path)
        self.fc: list[list[Any]] = []
        self.records = 0
        self.errors = 0
        self._w: Any = None
        if self.path is not None:
            from bloonsim.live.declog import JsonlWriter

            self._w = JsonlWriter(self.path)

    def write(self, record: dict[str, Any]) -> None:
        self.records += 1
        if record.get("type") == "tables":
            try:
                self.fc.append(fc_row(record))
            except Exception:  # noqa: BLE001 - a malformed record never stops the game
                self.errors += 1
        if self._w is not None:
            self._w.write(record)

    def close(self) -> None:
        w, self._w = self._w, None
        if w is not None:
            w.close()

    def discard(self) -> None:
        """Close and remove the log file (a won or drawn game keeps no log)."""
        self.close()
        if self.path is not None:
            try:
                self.path.unlink()
            except OSError:
                pass


# ------------------------------------------------------------------------------------------------------------------
#: the row's fields, in order (design §3)
ROW_FIELDS = ("schema", "version", "commit", "params_sha256", "bot", "fid", "seat", "opp_kind", "map", "bot_side",
              "bot_slot", "mode", "ruleset", "seed", "tier", "bot_towers", "opp_towers", "result", "score",
              "adjudicated", "reason", "end_round", "end_tick", "lives", "digest", "rounds", "actions", "counts", "fc",
              "opp_stats", "forks", "wall_s", "log", "crash")


def result_of(score: float) -> str:
    return "win" if score > 0.5 else "loss" if score < 0.5 else "draw"


def build_row(*, version: Mapping[str, Any], fixture: Mapping[str, Any], tier: str, game: Mapping[str, Any] | None = None,
              score: float | None = None, adjudicated: bool = False, reason: str | None = None,
              end_round: int | None = None, end_tick: int | None = None, lives: Sequence[int] | None = None,
              digest: str | None = None, sampler: Sampler | None = None, actions: Sequence[Sequence[Any]] = (),
              counts: Mapping[str, Any] | None = None, fc: Sequence[Sequence[Any]] = (),
              opp_stats: Mapping[str, Any] | None = None, forks: int | None = None, wall_s: float | None = None,
              log: str | None = None, crash: str | None = None) -> dict[str, Any]:
    """The ``league-game/1`` row (design §3). ``game``: the configuration facts (``map``, ``bot_side``, ``bot_slot``,
    ``mode``, ``ruleset``, ``seed``, ``bot_towers``, ``opp_towers``; missing ones are None). A ``crash`` is a loss
    (score 0) whatever ``score`` says."""
    g = dict(game or {})
    if crash is not None:
        score, adjudicated = 0.0, False
    sc = 0.0 if score is None else float(score)
    row: dict[str, Any] = {
        "schema": SCHEMA, "version": version.get("id"), "commit": version.get("commit"),
        "params_sha256": version.get("params_sha256"), "bot": version.get("bot"),
        "fid": fixture.get("fid"), "seat": fixture.get("seat"), "opp_kind": "pro_recorded",
        "map": g.get("map"), "bot_side": g.get("bot_side"), "bot_slot": g.get("bot_slot"), "mode": g.get("mode"),
        "ruleset": g.get("ruleset"), "seed": g.get("seed", fixture.get("seed")), "tier": tier,
        "bot_towers": list(g.get("bot_towers") or []), "opp_towers": list(g.get("opp_towers") or []),
        "result": result_of(sc), "score": sc, "adjudicated": bool(adjudicated), "reason": reason,
        "end_round": end_round, "end_tick": end_tick, "lives": None if lives is None else [int(x) for x in lives],
        "digest": digest, "rounds": sampler.rounds() if sampler is not None else [],
        "actions": [list(a) for a in actions], "counts": dict(counts or {}), "fc": [list(r) for r in fc],
        "opp_stats": dict(opp_stats or {}), "forks": forks, "wall_s": _r(wall_s, 2), "log": log, "crash": crash,
    }
    return {k: row[k] for k in ROW_FIELDS}


def append_row(path: str | Path, row: Mapping[str, Any]) -> None:
    """Append ``row`` as one JSON line (a single ``O_APPEND`` write)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(row, separators=(",", ":"), default=str) + "\n").encode("utf-8")
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def read_rows(path: str | Path) -> list[dict[str, Any]]:
    """The rows of a games file ([] when it does not exist; unreadable lines skipped)."""
    p = Path(path)
    if not p.is_file():
        return []
    out = []
    with open(p, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(r, dict):
                out.append(r)
    return out


def iter_rows(paths: Iterable[str | Path]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in paths:
        out += read_rows(p)
    return out


__all__ = ["FC_FIELDS", "ForecastSink", "REBUY_PX", "ROW_FIELDS", "SCHEMA", "Sampler", "append_row", "build_row",
           "fc_row", "read_rows", "result_of"]
