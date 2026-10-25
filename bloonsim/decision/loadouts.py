"""The per-map loadout table: which three towers the bot brings to a map, from the recorded top-100 players.

Design: ``docs/strategy/PRO_DATA_TO_DEFAULTS_2026-10-25.md`` section 1A (branch ``pro-loadout``, brief B0).

Table (``bloonsim/decision/loadouts.json``, written by ``python -m bloonsim.decision.loadouts build``)::

    {"version": 1,
     "source": {"dataset", "manifest_sha256", "group", "rank_max", "matches", "players"},
     "weights": {"winner": 1.0, "loser": 0.25, "unknown": 0.5},
     "params": {"min_n": 5, "split_min_n": 10, "split_share": 0.25, "selectable": 3},
     "maps": {"<map>": {"n": .., "any": [row, ...], "left": [...], "right": [...]},   # left/right: split rule
              "*": {"n": .., "any": [row, ...]}}}                                     # pooled over maps

    row = {"key": "BananaFarm+BoomerangThrower+NinjaMonkey", "towers": [sorted three], "weight": .., "n": ..,
           "wins": .., "losses": .., "unknown": .., "lottery_seen": {"<tower>": count}, "playable": bool,
           "refused": ["<tower> <purchase order>: <reason>", ...], "lines": "pro/<map>/<key>" | "pro/_pool/<key>"}

* **Players**: one per (match, slot) of a human match (``dataset_tables.HUMAN_KINDS``) of the group (``mode/ruleset``,
  default ``Arena/Default``) whose ``players[slot].rank`` (the auto-recorder's session log, section 1.3) is not None
  and ``<= rank_max``; unranked players never enter.
* **Loadout key** = the first :data:`SELECTABLE` towers of the record's loadout, sorted, joined by ``+``; a longer
  loadout's extra tower is the lobby's lottery roll (it is appended last) and counts in the row's ``lottery_seen``.
* **Weight** = sum of the players' result weights: winner 1.0, loser 0.25, both 0.5 when ``result.winner`` is None.
  Rows are ordered by weight, then ``n``, then key (descending, descending, ascending).
* **Sides**: ``"left"`` / ``"right"`` lists are written only when both sides have ``>= split_min_n`` players and the
  share of the side's weight of either side's top loadout differs between the sides by more than ``split_share``.
* **Playable**: every tower of the row has every purchase order of ``tests/fast/sweep_verdicts.json`` in ``ok``
  (recomputed at build time, injectable in tests); a refused row keeps its weight and is skipped by the choice.

Choice (:func:`choose`): on a map with ``n >= min_n`` players, the first playable row (of the side's list when the
map has one); else the first playable row of the pooled ``"*"`` entry when it has ``n >= min_n``; else the caller's
fixed loadout (the strategy's tower list: today's behaviour). A chosen row with the fixed loadout's towers returns
the fixed loadout itself (its order), so a player whose strategy already brings that loadout is not touched.

Plumbing: a ``search`` player spec with ``loadout=map`` (``search:default,behaviour=pro,loadout=map``; parsed by
:func:`split_loadout`) gets the chosen loadout in the harness (``eval.harness.build_jobs``, ``eval.players.loadout``)
and the arena (``decision.arena``), and :func:`follow` makes the decision player play it: the ``Planner`` resolves
the line of ``(map, loadout)`` (``Planner.line_for(map, towers)``: ``plans/pro/<map>/<key>.json``, then
``plans/pro/_pool/<key>.json``, then the fallback line with ``base.towers`` replaced, :func:`retarget_line`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

LOADOUTS_PATH = Path(__file__).with_name("loadouts.json")
VERDICTS_PATH = Path(__file__).resolve().parents[2] / "tests" / "fast" / "sweep_verdicts.json"
VERSION = 1
#: a map needs this many recorded top-100 players before its own rows decide (else the pooled row)
MIN_N = 5
#: the per-side split: players per side, and the share difference of a side's top loadout
SPLIT_MIN_N = 10
SPLIT_SHARE = 0.25
#: towers chosen in the lobby (``LobbyRules.SelectableTowerCount``, Default.mode); a longer loadout holds the roll
SELECTABLE = 3
WEIGHTS = {"winner": 1.0, "loser": 0.25, "unknown": 0.5}
GROUP = "Arena/Default"
RANK_MAX = 100
POOL = "*"
SIDES = ("left", "right")
#: values of the ``loadout=`` player-spec param
MODES = ("map",)


# ----------------------------------------------------------------------------------------------------------------
# keys and verdicts
# ----------------------------------------------------------------------------------------------------------------

def loadout_key(towers: Iterable[str]) -> str:
    """The sorted tower names joined by ``+`` (the ``plans/pro/<map>/<key>.json`` file stem)."""
    return "+".join(sorted(str(t) for t in towers))


def load_verdicts(path: str | Path | None = None) -> dict[str, dict[str, list[str]]]:
    """The committed compile verdicts ``{tower: {"ok" | "<kind>: <why>": [purchase orders]}}``."""
    return json.loads(Path(path or VERDICTS_PATH).read_text(encoding="utf-8"))


def playable(towers: Sequence[str], verdicts: Mapping[str, Mapping[str, Sequence[str]]]) -> tuple[bool, list[str]]:
    """(playable, refused): every purchase order of every tower compiles (only an ``ok`` group in ``verdicts``);
    ``refused`` lists ``"<tower> <order>: <reason>"`` (a tower without verdicts: ``"<tower>: no compile verdict"``)."""
    refused: list[str] = []
    for t in sorted(towers):
        v = verdicts.get(t)
        if not v or not v.get("ok"):
            refused.append(f"{t}: no compile verdict")
            continue
        for why in sorted(k for k in v if k != "ok"):
            refused += [f"{t} {seq}: {why}" for seq in v[why]]
    return not refused, refused


# ----------------------------------------------------------------------------------------------------------------
# build
# ----------------------------------------------------------------------------------------------------------------

def _group_of(rec: Mapping[str, Any]) -> str:
    return f"{rec.get('mode')}/{rec.get('ruleset')}"


def pro_players(recs: Iterable[Mapping[str, Any]], *, group: str = GROUP,
                rank_max: int = RANK_MAX) -> list[dict[str, Any]]:
    """One entry per ranked player: ``{match, slot, map, side, towers (chosen, sorted), lottery, result}``
    (``result`` = "winner" / "loser" / "unknown")."""
    from bloonsim.trace.dataset_tables import HUMAN_KINDS

    out: list[dict[str, Any]] = []
    for rec in recs:
        if rec.get("kind") not in HUMAN_KINDS or _group_of(rec) != group:
            continue
        winner = (rec.get("result") or {}).get("winner")
        sides = rec.get("sides") or list(SIDES)
        for p in rec.get("players") or ():
            rank = p.get("rank")
            if rank is None or int(rank) > int(rank_max):
                continue
            slot = int(p.get("slot", 0))
            towers = [str(t) for t in p.get("towers") or ()]
            if len(towers) < SELECTABLE:
                continue
            res = "unknown" if winner is None else ("winner" if int(winner) == slot else "loser")
            out.append({"match": rec.get("match_id"), "slot": slot, "map": rec.get("map"),
                        "side": p.get("side") or sides[slot], "towers": sorted(towers[:SELECTABLE]),
                        "lottery": towers[SELECTABLE:], "result": res})
    return out


def _rows(players: Sequence[Mapping[str, Any]], verdicts: Mapping[str, Any], lines_dir: str) -> list[dict[str, Any]]:
    acc: dict[str, dict[str, Any]] = {}
    for p in players:
        key = loadout_key(p["towers"])
        r = acc.setdefault(key, {"key": key, "towers": sorted(p["towers"]), "weight": 0.0, "n": 0, "wins": 0,
                                 "losses": 0, "unknown": 0, "lottery_seen": {}})
        r["weight"] += WEIGHTS[p["result"]]
        r["n"] += 1
        r[{"winner": "wins", "loser": "losses", "unknown": "unknown"}[p["result"]]] += 1
        for t in p["lottery"]:
            r["lottery_seen"][t] = r["lottery_seen"].get(t, 0) + 1
    rows = []
    for r in acc.values():
        ok, refused = playable(r["towers"], verdicts)
        r["lottery_seen"] = dict(sorted(r["lottery_seen"].items()))
        rows.append({**r, "weight": round(r["weight"], 6), "playable": ok, "refused": refused,
                     "lines": f"pro/{lines_dir}/{r['key']}"})
    rows.sort(key=lambda r: (-r["weight"], -r["n"], r["key"]))
    return rows


def _share(rows: Sequence[Mapping[str, Any]], key: str) -> float:
    tot = sum(r["weight"] for r in rows)
    return sum(r["weight"] for r in rows if r["key"] == key) / tot if tot > 0 else 0.0


def sides_differ(left: Sequence[Mapping[str, Any]], right: Sequence[Mapping[str, Any]], *,
                 min_n: int = SPLIT_MIN_N, share: float = SPLIT_SHARE) -> bool:
    """The split rule: both sides have ``>= min_n`` players and the top loadout of either side takes a share of its
    side's weight that differs from its share on the other side by more than ``share``."""
    if sum(r["n"] for r in left) < min_n or sum(r["n"] for r in right) < min_n:
        return False
    tops = {rows[0]["key"] for rows in (left, right) if rows}
    return any(abs(_share(left, k) - _share(right, k)) > share for k in tops)


def build_table(recs: Iterable[Mapping[str, Any]], *, verdicts: Mapping[str, Any] | None = None,
                group: str = GROUP, rank_max: int = RANK_MAX, dataset: str = "real_matches",
                manifest_sha256: str | None = None) -> dict[str, Any]:
    """The loadout table of the records (see the module docstring); ``verdicts`` None = the committed file."""
    vd = load_verdicts() if verdicts is None else verdicts
    players = pro_players(recs, group=group, rank_max=rank_max)
    maps: dict[str, Any] = {}
    for m in sorted({str(p["map"]) for p in players}):
        mp = [p for p in players if p["map"] == m]
        entry: dict[str, Any] = {"n": len(mp), "any": _rows(mp, vd, m)}
        left = _rows([p for p in mp if p["side"] == "left"], vd, m)
        right = _rows([p for p in mp if p["side"] == "right"], vd, m)
        if sides_differ(left, right):
            entry["left"], entry["right"] = left, right
        maps[m] = entry
    if players:
        maps[POOL] = {"n": len(players), "any": _rows(players, vd, "_pool")}
    return {
        "version": VERSION,
        "source": {"dataset": dataset, "manifest_sha256": manifest_sha256, "group": group, "rank_max": int(rank_max),
                   "matches": len({p["match"] for p in players}), "players": len(players)},
        "weights": dict(WEIGHTS),
        "params": {"min_n": MIN_N, "split_min_n": SPLIT_MIN_N, "split_share": SPLIT_SHARE, "selectable": SELECTABLE},
        "maps": maps,
    }


def dumps(table: Mapping[str, Any]) -> str:
    return json.dumps(table, indent=1, sort_keys=False) + "\n"


# ----------------------------------------------------------------------------------------------------------------
# choice
# ----------------------------------------------------------------------------------------------------------------

_TABLE: dict[str, Any] | None = None


def load_table(path: str | Path | None = None) -> dict[str, Any]:
    """The committed table (cached), or the file at ``path``."""
    global _TABLE
    if path is not None:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    if _TABLE is None:
        t = json.loads(LOADOUTS_PATH.read_text(encoding="utf-8"))
        if int(t.get("version", 0)) != VERSION:
            raise ValueError(f"{LOADOUTS_PATH}: version {t.get('version')!r} (this code reads {VERSION})")
        _TABLE = t
    return _TABLE


def _first_playable(rows: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    return next((r for r in rows if r.get("playable")), None)


def choice(map_name: str, side: str | None = None, *, table: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    """``{"towers", "source", "row"}`` of the table's choice for ``map_name`` (and ``side``), None = no row applies
    (the caller's fixed loadout). ``source``: ``map:<map>``, ``side:<map>/<side>`` or ``pool``."""
    t = load_table() if table is None else table
    min_n = int((t.get("params") or {}).get("min_n", MIN_N))
    maps = t.get("maps") or {}
    m = maps.get(map_name)
    if m is not None and int(m.get("n", 0)) >= min_n:
        own = side in SIDES and side in m
        r = _first_playable(m[side] if own else m.get("any", ()))
        if r is not None:
            return {"towers": tuple(r["towers"]), "source": f"side:{map_name}/{side}" if own else f"map:{map_name}",
                    "row": dict(r)}
    pool = maps.get(POOL)
    if pool is not None and int(pool.get("n", 0)) >= min_n:
        r = _first_playable(pool.get("any", ()))
        if r is not None:
            return {"towers": tuple(r["towers"]), "source": "pool", "row": dict(r)}
    return None


def choose(map_name: str, side: str | None = None, *, fallback: Sequence[str] = (),
           table: Mapping[str, Any] | None = None) -> tuple[str, ...]:
    """The bot's loadout for ``map_name`` / ``side``: the table's choice, else ``fallback`` (the strategy's fixed
    loadout). A choice with the fallback's towers returns ``fallback`` itself (its order)."""
    c = choice(map_name, side, table=table)
    if c is None:
        return tuple(fallback)
    if fallback and loadout_key(fallback) == loadout_key(c["towers"]):
        return tuple(fallback)
    return tuple(c["towers"])


# ----------------------------------------------------------------------------------------------------------------
# player plumbing
# ----------------------------------------------------------------------------------------------------------------

def split_loadout(spec: str) -> tuple[str, str | None]:
    """A ``search`` spec -> (the spec without its ``loadout=`` option, the option's value or None). Any other spec,
    and a ``search`` spec without the option, is returned as is (byte-equal)."""
    t = spec.strip()
    if not t.startswith("search") or "loadout=" not in t:
        return t, None
    head, at, beh = t.rpartition("@") if "@" in t else (t, "", "")
    name, colon, rest = head.partition(":")
    keep, value = [], None
    for part in (rest.split(",") if colon else []):
        k, eq, v = part.partition("=")
        if eq and k.strip() == "loadout":
            value = v.strip()
        else:
            keep.append(part)
    if value is None:
        return t, None
    if value not in MODES:
        raise ValueError(f"loadout={value!r} in {spec!r}: one of {MODES}")
    out = f"{name}:{','.join(keep)}" if keep else name
    return out + (f"@{beh}" if at else ""), value


def retarget_line(line: Any, towers: Sequence[str]) -> Any:
    """``line`` with ``base.towers = towers``: place steps of towers outside the loadout are dropped with every
    later step on their refs (and their refs leave the rushes' ``sell_refs``); the eco windows are kept. The
    remaining place steps take book / ``SpotPlanner`` spots like any step (``ScriptedPlayer._choose_spot``)."""
    keep = set(towers)
    dropped = {s.ref for s in line.build if s.kind == "place" and s.tower not in keep}
    build = tuple(s for s in line.build if s.ref not in dropped)
    rushes = tuple(replace(r, sell_refs=tuple(x for x in r.sell_refs if x not in dropped)) for r in line.base.rushes)
    base = replace(line.base, towers=tuple(towers), rushes=rushes)
    meta = {**dict(line.meta), "loadout": {"key": loadout_key(towers), "from": loadout_key(line.towers),
                                           "dropped_refs": sorted(dropped)}}
    out = replace(line, build=build, base=base, meta=meta)
    out.to_config()  # validates the build order
    return out


def follow(player: Any, towers: Sequence[str]) -> bool:
    """Make the decision ``player`` play ``towers`` (call before its ``reset``): its ``Planner`` resolves the line
    of ``(map, towers)`` at ``reset``. A player without a ``Planner`` whose strategy already brings that loadout is
    left as it is (False); one with another loadout gets a ``Planner`` of its base strategy. True = following."""
    towers = tuple(towers)
    lp = getattr(player, "line_planner", None)
    if lp is None:
        cfg = getattr(player, "cfg", None)
        if cfg is not None and loadout_key(cfg.towers) == loadout_key(towers):
            return False
        if not hasattr(player, "set_line"):
            raise ValueError(f"loadout=map: player {getattr(player, 'name', player)!r} plays no line (a decision "
                             f"player spec is needed)")
        from bloonsim.decision.planner import Planner

        scfg = getattr(player, "scfg", None)
        lp = Planner(fallback=str(getattr(scfg, "base", "meta")))
        player.line_planner = lp
    lp.towers = towers
    return True


# ----------------------------------------------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------------------------------------------

def _sha256_file(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None


def _main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m bloonsim.decision.loadouts")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help=f"build the table from the dataset (writes {LOADOUTS_PATH.name})")
    b.add_argument("--dataset", type=Path, default=None, help="dataset directory (default game_data/datasets/"
                                                              "real_matches)")
    b.add_argument("--group", default=GROUP)
    b.add_argument("--rank-max", type=int, default=RANK_MAX)
    b.add_argument("--verdicts", type=Path, default=None)
    b.add_argument("--out", type=Path, default=LOADOUTS_PATH)
    b.add_argument("--dry-run", action="store_true", help="print the table, write nothing")
    s = sub.add_parser("show", help="the choice per map")
    s.add_argument("maps", nargs="*")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        from bloonsim.trace.dataset import MANIFEST, default_dataset_dir, load_matches

        ds = Path(a.dataset) if a.dataset is not None else default_dataset_dir()
        recs = load_matches(ds)
        table = build_table(recs, verdicts=load_verdicts(a.verdicts), group=a.group, rank_max=a.rank_max,
                            dataset=ds.name, manifest_sha256=_sha256_file(ds / MANIFEST))
        text = dumps(table)
        if a.dry_run:
            print(text, end="")
        else:
            Path(a.out).write_text(text, encoding="utf-8")
            print(f"{a.out}: {table['source']['players']} players of {table['source']['matches']} matches, "
                  f"{len([m for m in table['maps'] if m != POOL])} maps")
        return 0
    from bloonsim.eval.harness import COMPETITIVE_MAPS

    for m in a.maps or COMPETITIVE_MAPS:
        for side in SIDES:
            c = choice(m, side)
            print(f"{m} {side}: " + (f"{loadout_key(c['towers'])} ({c['source']})" if c else "fixed (strategy)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
