"""Match configuration of a trace: map, field sides, mode / ruleset and both loadouts.

Version-2 traces record it (``setup`` record per slot, see :mod:`bloonsim.trace.format`); :func:`trace_setup`
turns it into bloonsim names. Older traces have no ``setup`` record: :func:`infer_map` fits the recorded bloon
positions against every map route (both sides) and :func:`infer_loadouts` collects the towers / powers seen.

Map fit: for each slot, the bloons of each engine path (``path_index``) give samples ``(x, y, distance)``. For each
map, side and route, the route point at ``distance`` is compared with ``(x, y)`` after the best translation (field
offset on screen, e.g. the right field starts at x = 256); the score of a (map, side) is the sample-weighted RMS
of each path's best route. The best map wins; confidence compares it with the runner-up.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Sequence

if TYPE_CHECKING:
    from bloonsim.data.gamedata import GameData
    from bloonsim.trace.reader import Trace

SIDE_NAMES = ("left", "right")  # CMap::Load (0x100227993): eSide 0 -> "left", else "right"
DIFFICULTIES = ("Easy", "Medium", "Hard")


# ------------------------------------------------------------------------------------------------------------------
@dataclass
class TraceSetup:
    """bloonsim-ready configuration (names already mapped); ``source`` says where each part came from."""

    map_name: str | None = None
    map_sides: tuple[str, str] = ("left", "right")
    mode: str | None = None
    ruleset: str | None = None
    towers: tuple[list[str], list[str]] = field(default_factory=lambda: ([], []))
    powers: tuple[list[str], list[str]] = field(default_factory=lambda: ([], []))
    source: dict[str, str] = field(default_factory=dict)  # "map"/"mode"/"loadouts" -> "recorded" | "inferred" | ...
    #: a recorded loadout holds more than SelectableTowerCount towers and the recorded rules allow the random roll
    #: (LobbyRules.CanRollLottery): -> ``MatchConfig.lottery_tower`` (see :func:`lottery_from_loadouts`)
    lottery_tower: bool = False
    #: [spectator] the match record says the trace was recorded spectating (Battles TV: both fields are mirrors,
    #: ``simtype0 = simtype1 = 1``) -> ``MatchConfig.spectator`` (round starts, tower reseeds and lives from the trace)
    spectating: bool = False
    #: [v8] the arena room of the match (``Trace.room``: name, crc, icon); None before recorder v8
    room: dict[str, Any] | None = None
    notes: list[str] = field(default_factory=list)
    fit: "MapFit | None" = None


def resolve_map_name(name: str, map_names: Iterable[str]) -> str | None:
    """Game LevelDefinitions name -> bloonsim map name (the same directory names; case / separators tolerated)."""
    names = list(map_names)
    if name in names:
        return name

    def norm(s: str) -> str:
        return "".join(ch for ch in s.lower() if ch.isalnum())

    by = {norm(n): n for n in names}
    return by.get(norm(name.rsplit("/", 1)[-1]))


def _rule_base(s: str) -> str:
    """'Modes/Assault.mode' / 'Assets/JSON/GameModeDefinitions/Modes/Assault' / 'Assault' -> 'Assault'
    (CGameRuleFactory::GetInfo 0x100086656 keeps the text after the last '/')."""
    b = s.replace("\\", "/").rsplit("/", 1)[-1]
    return b[:-5] if b.endswith(".mode") else b


def resolve_mode_ruleset(game_mode: str | None, rules: Sequence[str],
                         root: str | Path | None = None) -> tuple[str | None, str | None, list[str]]:
    """(mode, ruleset, notes) from the recorded eGameModes name and rule (mode file) names.

    The game loads ``Default -> <difficulty> -> <mode> -> the ruleset's rules`` (CGame::LoadRules 0x100214cda over
    SGameScreenPacket+0x320). bloonsim takes a mode and a ruleset (``RuleSets/<ruleset>.ruleset``); the ruleset is
    the one whose ``rules`` list equals the recorded tail (several rulesets can share a list: they compose to the same
    rules, the shortest name is taken)."""
    from bloonsim.data import jsonc
    from bloonsim.data.locate import find_game_data_root

    notes: list[str] = []
    base = [_rule_base(r) for r in rules]
    rest = [b for b in base if b != "Default"]
    diffs = [b for b in rest if b in DIFFICULTIES]
    if diffs and diffs[0] != "Medium":
        notes.append(f"game difficulty {diffs[0]} (bloonsim always composes Medium)")
    rest = [b for b in rest if b not in DIFFICULTIES]
    try:
        d = Path(find_game_data_root(root)) / "GameModeDefinitions"
    except Exception as e:  # pragma: no cover - data missing
        return game_mode, None, [f"game data not found: {e}"]
    mode = None
    if rest and (d / "Modes" / f"{rest[0]}.mode").is_file() and (game_mode is None or rest[0] == game_mode):
        mode, tail = rest[0], rest[1:]
    elif game_mode and (d / "Modes" / f"{game_mode}.mode").is_file():
        mode = game_mode
        tail = rest[1:] if rest and rest[0] == game_mode else [b for b in rest if b != game_mode]
    else:
        tail = rest
    if not rules:
        return mode, None, notes + ["no rule names recorded"]
    lists = []
    for p in sorted((d / "RuleSets").glob("*.ruleset")):
        try:
            lists.append((p.stem, [str(x) for x in jsonc.load(p).get("rules", [])]))
        except Exception:
            continue
    cands = [n for n, rl in lists if rl == tail]
    if not cands:
        # [verify2] session-only modes (Private, appended for private lobbies) carry only LobbyRules: no in-game effect
        # and no ruleset lists them; without an exact match they are dropped and the rest matched
        lobby_only = []
        for b in tail:
            try:
                if set(jsonc.load(d / "Modes" / f"{b}.mode")) <= {"LobbyRules"}:
                    lobby_only.append(b)
            except Exception:
                pass
        if lobby_only:
            tail = [b for b in tail if b not in lobby_only]
            notes.append(f"lobby-only rules ignored: {', '.join(lobby_only)}")
            cands = [n for n, rl in lists if rl == tail]
    if not cands:
        notes.append(f"no RuleSets/*.ruleset lists the recorded rules {tail}")
        return mode, None, notes
    cands.sort(key=lambda n: (len(n), n))
    if len(cands) > 1:
        notes.append(f"rulesets with the same rules {tail}: {', '.join(cands)} (identical merged rules; taking "
                     f"{cands[0]})")
    return mode, cands[0], notes


def lottery_from_loadouts(towers: Sequence[Sequence[str]], rules: Sequence[str], mode: str | None,
                          ruleset: str | None, root: str | Path | None = None) -> tuple[bool, list[str]]:
    """(lottery_tower, notes): does a loadout use the lobby's random-roll ("lottery") slot?

    The game records neither the ruleset name nor a roll flag, only the final tower list (SGameSetup+0x70) and the
    rule files (SGameScreenPacket+0x320). A loadout longer than ``LobbyRules.SelectableTowerCount`` (3, Default.mode)
    holds the rolled tower; that is legal when the merged ``LobbyRules.CanRollLottery`` is true (Default.mode true,
    FreePowerups.mode true with MaxLotteryRolls 2). Recorded rule files outside the composed (mode, ruleset) stack
    (lobby-only files such as ``DisableLotteryTower``) are layered on top for this flag. Returns False (with a note)
    when the recorded rules forbid the roll, so ``validate_config`` rejects the loadout."""
    from bloonsim.data import jsonc
    from bloonsim.data.locate import find_game_data_root
    from bloonsim.data.rules import compose_rules

    n = max((len(t) for t in towers), default=0)
    if not (mode and ruleset):
        return False, ([f"loadout of {n} towers: no ruleset resolved, lottery slot not assumed"] if n > 3 else [])
    try:
        root_p = Path(find_game_data_root(root))
        r = compose_rules(root_p, mode, ruleset)
    except Exception as e:  # pragma: no cover - data missing
        return False, [f"rules not composed for the lottery check: {e}"]
    if n <= r.selectable_tower_count:
        return False, []
    allowed, src = r.can_roll_lottery, r.source("can_roll_lottery")
    stack = {_rule_base(f) for f in r.files}
    for b in (_rule_base(x) for x in rules):
        if b in stack or b in DIFFICULTIES:
            continue
        try:
            lr = jsonc.load(root_p / "GameModeDefinitions" / "Modes" / f"{b}.mode").get("LobbyRules", {})
        except Exception:
            continue
        if "CanRollLottery" in lr:
            allowed, src = bool(lr["CanRollLottery"]), f"Modes/{b}.mode (recorded, outside the ruleset)"
    if not allowed:
        return False, [f"a loadout has {n} towers > SelectableTowerCount {r.selectable_tower_count}, but "
                       f"LobbyRules.CanRollLottery is false ({src})"]
    return True, [f"lottery tower: a loadout has {n} towers = SelectableTowerCount {r.selectable_tower_count} "
                  f"({r.source('selectable_tower_count')}) + 1 random roll (LobbyRules.CanRollLottery true, {src})"]


# ------------------------------------------------------------------------------------------------------------------
@dataclass
class MapCandidate:
    map_name: str
    sides: dict[int, str]  # slot -> best side
    rms: float  # robust RMS (residuals capped at RESIDUAL_CAP px), sample-weighted over every fitted slot
    inliers: float  # fraction of samples within INLIER_PX of the route point
    per_slot: dict[int, float]  # slot -> robust RMS
    offsets: dict[int, tuple[float, float]]  # slot -> fitted translation (game - map coordinates)


@dataclass
class MapFit:
    best: MapCandidate | None
    ranking: list[MapCandidate]
    samples: dict[int, int]  # slot -> samples used

    @property
    def runner_up(self) -> MapCandidate | None:
        return self.ranking[1] if len(self.ranking) > 1 else None

    @property
    def confidence(self) -> str:
        """``high``: >= 90 % of the samples lie within 1 px of the best map's routes and the runner-up explains
        < 50 % of them; ``medium``: >= 60 % and the runner-up's robust RMS is >= 3x worse; else ``low``."""
        b, r = self.best, self.runner_up
        if b is None:
            return "none"
        r_inl = r.inliers if r is not None else 0.0
        ratio = (r.rms / max(b.rms, 1e-6)) if r is not None else math.inf
        if b.inliers >= 0.9 and r_inl < 0.5:
            return "high"
        if b.inliers >= 0.6 and ratio >= 3.0:
            return "medium"
        return "low"

    def describe(self) -> str:
        b, r = self.best, self.runner_up
        if b is None:
            return "map fit: no bloon samples"
        sides = ", ".join(f"slot {s} {sd} (offset {round(b.offsets[s][0], 1) + 0.0:.1f},"
                          f"{round(b.offsets[s][1], 1) + 0.0:.1f})"
                          for s, sd in sorted(b.sides.items()))
        alt = (f"; runner-up {r.map_name} {100 * r.inliers:.1f} % within {INLIER_PX:g} px, robust RMS "
               f"{r.rms:.2f} px") if r is not None else ""
        return (f"map fit: {b.map_name} ({sides}): {100 * b.inliers:.1f} % of {sum(self.samples.values())} bloon "
                f"samples within {INLIER_PX:g} px, robust RMS {b.rms:.3f} px{alt}; confidence {self.confidence}")


def _route_tables(root: Path, name: str, side: str) -> list[tuple[list[float], list[tuple[float, float]]]]:
    """(cum, points) of every route of one map side (paths only: masks are not decoded)."""
    from bloonsim.data import jsonc
    from bloonsim.data.maps import LEVEL_DIR, build_route, parse_path

    p = root / LEVEL_DIR / name / f"{name}_{side}.path"
    if not p.is_file():
        return []
    nodes, links = parse_path(jsonc.load(p))
    out = []
    for i in range(len(nodes)):
        r = build_route(nodes, links, i)
        if len(r.points) >= 2:
            out.append((list(r.cum), list(r.points)))
    return out


def _point_at(cum: list[float], pts: list[tuple[float, float]], d: float) -> tuple[float, float] | None:
    if d < 0 or d > cum[-1] + max(2.0, 0.01 * cum[-1]):
        return None  # past the end of this route (beyond float / length-convention slack)
    j = min(max(bisect.bisect_right(cum, d) - 1, 0), len(pts) - 2)
    seg = cum[j + 1] - cum[j]
    t = 0.0 if seg <= 0 else min(max((d - cum[j]) / seg, 0.0), 1.0)
    (x0, y0), (x1, y1) = pts[j], pts[j + 1]
    return x0 + (x1 - x0) * t, y0 + (y1 - y0) * t


#: residuals are capped at this many px (robust score: a few displaced bloons must not hide an exact fit)
RESIDUAL_CAP = 20.0
#: a sample within this many px of the route point is an inlier
INLIER_PX = 1.0


def _median(v: list[float]) -> float:
    s = sorted(v)
    n = len(s)
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def _fit_group(samples: list[tuple[float, float, float]], cum: list[float],
               pts: list[tuple[float, float]]) -> tuple[float, int, tuple[float, float]]:
    """(sum of capped squared residuals, inliers, translation) after the median translation; inf if a distance lies
    past the end of the route."""
    pred = []
    for x, y, d in samples:
        p = _point_at(cum, pts, d)
        if p is None:
            return math.inf, 0, (0.0, 0.0)
        pred.append(p)
    tx = _median([s[0] - p[0] for s, p in zip(samples, pred)])
    ty = _median([s[1] - p[1] for s, p in zip(samples, pred)])
    cap2 = RESIDUAL_CAP * RESIDUAL_CAP
    sse, inl = 0.0, 0
    for s, p in zip(samples, pred):
        r2 = (s[0] - p[0] - tx) ** 2 + (s[1] - p[1] - ty) ** 2
        sse += min(r2, cap2)
        inl += r2 <= INLIER_PX * INLIER_PX
    return sse, inl, (tx, ty)


def collect_bloon_samples(tr: "Trace", per_path: int = 300) -> dict[int, dict[int, list[tuple[float, float, float]]]]:
    """slot -> path_index -> up to ``per_path`` (x, y, distance) samples spread over the distance range."""
    raw: dict[int, dict[int, dict[int, tuple[float, float, float]]]] = {}
    for fr in tr.frames():
        for b in fr.bloons:
            if b["removed"] or not (b["distance"] > 0):
                continue
            x, y, d = float(b["x"]), float(b["y"]), float(b["distance"])
            if not all(math.isfinite(v) for v in (x, y, d)):
                continue
            # one sample per (path, rounded distance): bloons repeat the same track
            raw.setdefault(fr.slot, {}).setdefault(b["path_index"], {}).setdefault(int(d), (x, y, d))
    out: dict[int, dict[int, list[tuple[float, float, float]]]] = {}
    for s, paths in raw.items():
        for pi, by_d in paths.items():
            vals = [by_d[k] for k in sorted(by_d)]
            if len(vals) < 8:
                continue  # too short to tell routes apart
            step = max(1, len(vals) // per_path)
            out.setdefault(s, {})[pi] = vals[::step][:per_path]
    return out


def infer_map(tr: "Trace", gd: "GameData", *, per_path: int = 300,
              samples: dict[int, dict[int, list[tuple[float, float, float]]]] | None = None) -> MapFit:
    """Rank every map of ``gd.map_list`` by how well its routes explain the recorded bloon positions."""
    samples = collect_bloon_samples(tr, per_path) if samples is None else samples
    counts = {s: sum(len(v) for v in g.values()) for s, g in samples.items()}
    if not counts:
        return MapFit(None, [], {})
    root = Path(gd.root)
    ranking: list[MapCandidate] = []
    for name, _display, _water in gd.map_list:
        routes = {side: _route_tables(root, name, side) for side in SIDE_NAMES}
        sides: dict[int, str] = {}
        per_slot: dict[int, float] = {}
        offsets: dict[int, tuple[float, float]] = {}
        total_sse, total_n, total_inl = 0.0, 0, 0
        ok = True
        for s, groups in samples.items():
            largest = max(groups, key=lambda k: len(groups[k]))
            best_side = None
            for side in SIDE_NAMES:
                if not routes[side]:
                    continue
                sse_s, n_s, inl_s, off_s = 0.0, 0, 0, (0.0, 0.0)
                for pi, g in groups.items():
                    best = min((_fit_group(g, cum, pts) for cum, pts in routes[side]), key=lambda e: e[0])
                    sse_s += best[0]
                    n_s += len(g)
                    inl_s += best[1]
                    if pi == largest:
                        off_s = best[2]
                if best_side is None or sse_s < best_side[1]:
                    best_side = (side, sse_s, n_s, inl_s, off_s)
            if best_side is None or not math.isfinite(best_side[1]):
                ok = False  # some recorded distance lies past every route of this map
                break
            sides[s] = best_side[0]
            per_slot[s] = math.sqrt(best_side[1] / max(best_side[2], 1))
            offsets[s] = best_side[4]
            total_sse += best_side[1]
            total_n += best_side[2]
            total_inl += best_side[3]
        if ok:
            ranking.append(MapCandidate(name, sides, math.sqrt(total_sse / max(total_n, 1)),
                                        total_inl / max(total_n, 1), per_slot, offsets))
    ranking.sort(key=lambda c: (c.rms, -c.inliers))
    return MapFit(ranking[0] if ranking else None, ranking, counts)


def infer_loadouts(tr: "Trace", gd: "GameData") -> tuple[tuple[list[str], list[str]], tuple[list[str], list[str]]]:
    """(towers per slot, powers per slot) seen in the trace, in order of first appearance."""
    from bloonsim.trace.view import Names

    nm = Names.of_trace(tr)
    towers: tuple[list[str], list[str]] = ([], [])
    powers: tuple[list[str], list[str]] = ([], [])
    for fr in tr.frames():
        if fr.slot not in (0, 1):
            continue
        for tw in fr.towers:
            n = nm.tower(tw["type"])
            if n in gd.towers and n not in gd.powers and n not in towers[fr.slot]:
                towers[fr.slot].append(n)
        for pw in fr.powers:
            n = nm.power(pw["key"])
            if n in gd.powers and n not in powers[fr.slot]:
                powers[fr.slot].append(n)
    return towers, powers


# ------------------------------------------------------------------------------------------------------------------
def trace_setup(tr: "Trace", gd: "GameData", *, fit_map: bool = True) -> TraceSetup:
    """The recorded configuration in bloonsim names; for traces without ``setup`` records (version 1), the map is
    fitted from bloon positions (``fit_map``) and loadouts are inferred from what was placed / used."""
    out = TraceSetup()
    out.spectating = bool((tr.match or {}).get("spectating"))
    room = getattr(tr, "room", None)
    out.room = room() if callable(room) else None
    recs = {s: tr.setup(s) for s in (0, 1)}
    map_names = [r[0] for r in gd.map_list]
    if any(recs.values()):
        names = {r["map"] for r in recs.values() if r and r.get("map")}
        if len(names) > 1:
            out.notes.append(f"slots loaded different maps: {sorted(names)}")
        for s in (0, 1):
            r = recs[s]
            if not r:
                continue
            if r.get("map") and out.map_name is None:
                m = resolve_map_name(r["map"], map_names)
                if m is None:
                    out.notes.append(f"recorded map {r['map']!r} is not a bloonsim map")
                else:
                    out.map_name = m
                    out.source["map"] = "recorded"
        sides = list(out.map_sides)
        for s in (0, 1):
            r = recs[s]
            if r is not None and r.get("side") in (0, 1):
                sides[s] = SIDE_NAMES[r["side"]]
        out.map_sides = (sides[0], sides[1])
        r0 = recs[0] or recs[1]
        mode, ruleset, notes = resolve_mode_ruleset(r0.get("game_mode_name"), r0.get("rules", []), gd.root)
        out.mode, out.ruleset = mode, ruleset
        out.notes += notes
        if mode or ruleset:
            out.source["mode"] = "recorded"
        for s in (0, 1):
            r = recs[s]
            if not r:
                continue
            for key, known, dst in (("towers", gd.towers, out.towers), ("powers", gd.powers, out.powers)):
                vals = [v for v in r.get(key, []) if v]
                bad = [v for v in vals if v not in known]
                if bad:
                    out.notes.append(f"slot {s} recorded {key} unknown to bloonsim: {bad}")
                dst[s][:] = [v for v in vals if v in known]
        out.source["loadouts"] = "recorded"
        out.lottery_tower, lnotes = lottery_from_loadouts(out.towers, r0.get("rules", []), mode, ruleset, gd.root)
        out.notes += lnotes
    if out.map_name is None and fit_map:
        fit = infer_map(tr, gd)
        out.fit = fit
        if fit.best is not None:
            out.map_name = fit.best.map_name
            out.source["map"] = f"inferred ({fit.confidence} confidence)"
            sides = list(out.map_sides)
            for s, sd in fit.best.sides.items():
                sides[s] = sd
            if len(fit.best.sides) == 1:  # the other slot had no bloons: assume the opposite side
                (s, sd), = fit.best.sides.items()
                sides[1 - s] = SIDE_NAMES[1 - SIDE_NAMES.index(sd)]
            out.map_sides = (sides[0], sides[1])
        out.notes.append(fit.describe())
    if "loadouts" not in out.source or not any(out.towers):
        t, p = infer_loadouts(tr, gd)
        for s in (0, 1):
            if not out.towers[s]:
                out.towers[s][:] = t[s]
            if not out.powers[s] and "loadouts" not in out.source:
                out.powers[s][:] = p[s]
        out.source.setdefault("loadouts", "inferred (towers placed / powers used)")
    return out


def describe(st: TraceSetup) -> list[str]:
    L = [f"map {st.map_name} sides {st.map_sides[0]},{st.map_sides[1]} [{st.source.get('map', 'none')}]",
         f"mode {st.mode} ruleset {st.ruleset} [{st.source.get('mode', 'default')}]",
         f"loadouts [{st.source.get('loadouts', 'none')}]: slot0 {st.towers[0]} powers {st.powers[0]} | "
         f"slot1 {st.towers[1]} powers {st.powers[1]}"]
    if st.spectating:
        L.append("recorded spectating: both fields are mirrors (round flow, tower reseeds and lives from the trace)")
    if st.room is not None:
        L.append(f"room {st.room['name']!r} crc {st.room['crc']:#x} icon {st.room['icon']!r}")
    return L + list(st.notes)


def setup_dict(r: dict[str, Any]) -> dict[str, Any]:
    """The user-facing fields of a ``setup`` record (for --info)."""
    return {k: r.get(k) for k in ("slot", "map", "side", "game_mode_name", "game_type", "difficulty", "rules",
                                  "towers", "powers")}


__all__ = ["TraceSetup", "MapFit", "MapCandidate", "trace_setup", "infer_map", "infer_loadouts",
           "resolve_map_name", "resolve_mode_ruleset", "lottery_from_loadouts", "collect_bloon_samples", "describe",
           "setup_dict"]
