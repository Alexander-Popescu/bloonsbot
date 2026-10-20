"""Canonical, comparable view of a frame, and the field-by-field comparison used by ``diff``.

The view keeps only fields that the game and the sim both define, with engine ids replaced by positions (bloon
ids, task ids and tower ids differ between the game and the sim; container *order* is CONFIRMED identical,
ES §10). Keys starting with ``_`` are labels (ids, class names): shown in reports, never compared.

Sections, in comparison order::

    player       cash income income_mult lives income_timer global_cd
    round        round active window
    timers       [{round threshold elapsed}]   (CGameScreen+0x1148 round-start timers; slot 0 frames only, sorted)
    powers       {power name: {elapsed, uses}}
    sent_queue   [{bloon count timer interval camo regen}]          (CRoundManager+0x48 queue)
    bloons       [{type x y distance health max_health popped statuses}]   (alive, vector order)
    towers       [{type x y ul0 ul1 target_mode rng weapons: [{slot state timer target shots balance}]}]
    aircraft     [{type parent x y angle mode target_x target_y pursuit weapons: [...]}]   (v4, manager order)
    projectiles  [{x y px py pierce hits owner target}]             (live CProjectile-derived tasks)

``target``/``owner``/``parent``/``pursuit`` are positions in ``bloons``/``towers`` of the same frame (-1 = none or
not found). ``aircraft`` is None for a frame that does not record aircraft (trace v1-v3): it is then not compared
(:func:`aircraft_compared`). ``target_x/y`` is the movement target (CAircraft+0x380, the cursor in FollowPlayer);
``pursuit`` is set in Pursuit mode only. ``balance`` is a bank weapon's banked money (trace v5); NaN = not a bank or
not recorded (v1-v4), which :func:`close` treats as "not recorded on one side".

``timers`` [a0, ROADMAP A0]: the round-start timers ``{threshold, elapsed, round}`` the recorder writes in slot 0
frames only (``recorder.cpp`` ``if (slot == 0 && gs)``; ``sim_export`` likewise), so a slot 1 view compares two empty
lists. Sorted by (round, threshold): the game's vector order after ``AddTimer`` need not match the sim's list order
(``match.rounds`` keeps the game's order, but the comparison does not depend on it). Not compared in Sandbox (no
``CGameScreen`` timers) nor on a spectator (the host's messages converted by latency): ``diff.SANDBOX_IGNORE`` /
``diff.SPECTATOR_IGNORE``.
"""

from __future__ import annotations

import fnmatch
import math
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Sequence

from bloonsim.constants import BLOON_TYPE_FLAGS, STATUS_FLAGS, TARGET_MODE_FLAGS
from bloonsim.trace import format as F
from bloonsim.trace.reader import Frame, flag_name

_BLOON_BY_FLAG = {v: k for k, v in BLOON_TYPE_FLAGS.items()}
MODE_BY_FLAG = {v: k for k, v in TARGET_MODE_FLAGS.items()}
_STATUS_BY_FLAG = {v: k for k, v in STATUS_FLAGS.items()}
_NAN = math.nan

#: compared by default; anything else in the view is informational
SECTIONS = ("player", "round", "timers", "powers", "sent_queue", "bloons", "towers", "aircraft", "projectiles")

Xform = Callable[[int, float, float], tuple[float, float]]


@dataclass
class Names:
    towers: list[str]
    powers: list[str]
    tower_mode: int = 0  # CFlagStringConvertor category mode: 0 -> flag 1 << i, else index i
    power_mode: int = 0
    classes: dict[int, str] | None = None  # [tv2-farm] vtable -> C++ class name (task kinds), when known

    @classmethod
    def of_trace(cls, tr: Any) -> "Names":
        return cls(list(tr.typenames.get(F.CAT_TOWERS, [])), list(tr.typenames.get(F.CAT_POWERS, [])),
                   tr.typemodes.get(F.CAT_TOWERS, 0), tr.typemodes.get(F.CAT_POWERS, 0),
                   dict(getattr(tr, "classes", None) or {}))

    def tower(self, flag: int) -> str:
        return flag_name(self.towers, flag, self.tower_mode)

    def power(self, flag: int) -> str:
        return flag_name(self.powers, flag, self.power_mode)


def bloon_name(flag: int) -> str:
    return _BLOON_BY_FLAG.get(flag, f"?{flag:#x}")


def status_names(mask: int) -> tuple[str, ...]:
    return tuple(_STATUS_BY_FLAG.get(1 << i, f"bit{i}") for i in range(64) if mask >> i & 1)


def canonical(fr: Frame, names: Names, xform: Xform | None = None) -> dict[str, Any]:
    slot = fr.slot

    def xy(x: float, y: float) -> tuple[float, float]:
        return xform(slot, x, y) if xform else (x, y)

    p = fr.player or {}
    r = fr.round or {}
    view: dict[str, Any] = {
        "player": {"cash": p.get("cash"), "income": p.get("income"), "income_mult": p.get("income_mult"),
                   "lives": p.get("lives"), "income_timer": p.get("income_timer"), "global_cd": p.get("global_cd")},
        "round": {"round": r.get("round"), "active": r.get("active"), "window": r.get("window")},
        "timers": sorted(({"round": int(t["round"]), "threshold": float(t["threshold"]),
                           "elapsed": float(t["elapsed"])} for t in fr.timers),
                         key=lambda t: (t["round"], t["threshold"])),
        "powers": {names.power(w["key"]): {"elapsed": w["elapsed"], "uses": w["uses"]}
                   for w in fr.powers},
        "sent_queue": [{"bloon": bloon_name(w["bloon_type"]), "count": w["count"], "timer": w["timer"],
                        "interval": w["interval"], "camo": w["camo"], "regen": w["regen"]}
                       for w in fr.waves if w["queue"] == 0],
    }
    bloons = [b for b in fr.bloons if not b["removed"]]
    bindex = {b["id"]: i for i, b in enumerate(bloons)}
    vb = []
    for b in bloons:
        x, y = xy(b["x"], b["y"])
        vb.append({"_id": b["id"], "type": bloon_name(b["type"]), "x": x, "y": y, "distance": b["distance"],
                   "health": b["health"], "max_health": b["max_health"],
                   "popped": int(b["flags"][F.BLOON_FLAG_POPPED_BYTE] != 0),
                   "statuses": status_names(b["status_mask"])})
    view["bloons"] = vb
    towers = [t for t in fr.towers if not t["removed"]]
    tindex = {t["id"]: i for i, t in enumerate(towers)}
    vt = []
    for t in towers:
        x, y = xy(t["x"], t["y"])
        vt.append({"_id": t["id"], "type": names.tower(t["type"]), "x": x, "y": y,
                   "ul0": t["ul0"], "ul1": t["ul1"], "target_mode": MODE_BY_FLAG.get(t["target_mode"],
                                                                                       t["target_mode"]),
                   "rng": t["rng"],
                   "weapons": [{"slot": w["slot"], "state": w["state"], "timer": w["timer"],
                                "target": bindex.get(w["target_id"], -1) if w["target_id"] else -1,
                                "shots": w["shots"], "balance": w.get("balance", _NAN)} for w in t["weapons"]]})
    view["towers"] = vt

    def weapons(t: dict[str, Any]) -> list[dict[str, Any]]:
        return [{"slot": w["slot"], "state": w["state"], "timer": w["timer"],
                 "target": bindex.get(w["target_id"], -1) if w["target_id"] else -1,
                 "shots": w["shots"], "balance": w.get("balance", _NAN)} for w in t["weapons"]]

    va: list[dict[str, Any]] | None = None
    if fr.aircraft is not None:
        va = []
        for a in fr.aircraft:
            if a["removed"]:
                continue
            x, y = xy(a["x"], a["y"])
            tx, ty = xy(a["target_x"], a["target_y"])
            mode = int(a["mode"])
            pid = a["pursuit_id"]
            va.append({"_id": a["id"], "type": names.tower(a["type"]), "parent": tindex.get(a["parent_id"], -1),
                       "x": x, "y": y, "angle": a["angle"], "mode": F.FLIGHT_MODES.get(mode, mode),
                       "target_x": tx, "target_y": ty,
                       "pursuit": bindex.get(pid, -1) if (mode == F.FLIGHT_PURSUIT and pid) else -1,
                       "weapons": weapons(a)})
    view["aircraft"] = va
    tby_id = {t["id"]: t for t in towers}
    vp = []
    for k in fr.tasks:
        # a projectile is listed for one more frame with dead = 1 after it dies (the sim export lists it too:
        # sim_export.DeadTaskRecorder), so that last frame is compared as well
        if not k["is_projectile"]:
            continue
        x, y = xy(k["x"], k["y"])
        px, py = xy(k["px"], k["py"])
        vp.append({"_id": k["id"], "_owner_type": _owner_type(k["owner_tower_id"], tby_id, names),
                   "dead": int(bool(k["dead"])), "x": x, "y": y, "px": px, "py": py,
                   "pierce": k["pierce"], "hits": k["hits"],
                   "owner": tindex.get(k["owner_tower_id"], -1),
                   "target": bindex.get(k["target_id"], -1) if k["target_id"] else -1})
    view["projectiles"] = vp
    return view


def aircraft_compared(real: dict[str, Any], sim: dict[str, Any]) -> bool:
    """Whether two canonical views both carry aircraft (a v1-v3 frame has ``aircraft`` None: not compared)."""
    return real.get("aircraft") is not None and sim.get("aircraft") is not None


def _owner_type(owner_id: int, towers: dict[int, dict[str, Any]], names: Names) -> str:
    """[fix-tool2] Label of a projectile's owner: the listed tower's type, ``"aircraft of <type>"`` for an aircraft
    (not a listed tower; its id is its parent's + 1 and the parent has sub-objects, ``n_children``), else ""."""
    t = towers.get(owner_id)
    if t is not None:
        return names.tower(t["type"])
    p = towers.get(owner_id - 1) if owner_id else None
    if p is not None and int(p.get("n_children", 0) or 0) > 0:
        return f"aircraft of {names.tower(p['type'])}"
    return ""


# ------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Difference:
    path: str  # e.g. "bloons[3].x"
    generic: str  # e.g. "bloons.*.x" (for --ignore)
    real: Any
    sim: Any
    label: str = ""  # entity label, e.g. "bloon #3 (Red, real id 45 / sim id 17)"

    def __str__(self) -> str:
        lab = f"  [{self.label}]" if self.label else ""
        return f"{self.path}: real={_fmt(self.real)} sim={_fmt(self.sim)}{lab}"


def _fmt(v: Any) -> str:
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k}={_fmt(x)}" for k, x in v.items() if not str(k).startswith("_")) + "}"
    return repr(v)


def ignored(generic: str, patterns: Sequence[str]) -> bool:
    if not patterns:
        return False
    parts = generic.split(".")
    for i in range(1, len(parts) + 1):
        g = ".".join(parts[:i])
        if any(fnmatch.fnmatchcase(g, pat) for pat in patterns):
            return True
    return False


#: Position keys compared with an absolute float32 floor (see :data:`POS_ABS_TOL`).
POS_KEYS = frozenset({"x", "y", "px", "py", "target_x", "target_y"})
#: [verify1] The game computes positions in world (screen) coordinates up to 512 wide; the sim keeps side-local
#: coordinates (engine.paths does bloon paths in world units exactly, but projectiles integrate locally), so the two
#: float32 grids differ by up to an ulp of 512 (6.1e-5) per operation. Positions therefore pass within 4 ulps of
#: 512 even where the relative tolerance is tighter (near the origin).
POS_ABS_TOL = 4 * 2.0 ** -14


def close(a: Any, b: Any, tol: float, abs_tol: float = 0.0) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        if a is None or b is None:
            return True
        fa, fb = float(a), float(b)
        if math.isnan(fa) or math.isnan(fb):
            return True  # not recorded on one side
        if fa == fb:
            return True
        return abs(fa - fb) <= max(tol * max(1.0, abs(fa), abs(fb)), abs_tol)
    if a is None or b is None:
        return True
    return a == b


def _label(section: str, i: int, a: dict[str, Any], b: dict[str, Any]) -> str:
    kind = {"bloons": "bloon", "towers": "tower", "projectiles": "projectile", "sent_queue": "sent wave",
            "weapons": "weapon slot", "aircraft": "aircraft", "timers": "round timer"}.get(section, section)
    what = a.get("type") or a.get("bloon") or a.get("_owner_type") or ""  # (projectiles: the owner's type)
    if section == "timers":
        what = f"round {a.get('round')}"
    ids = f"real id {a.get('_id')} / sim id {b.get('_id')}" if "_id" in a else ""
    inner = ", ".join(x for x in (str(what) if what else "", ids) if x)
    return f"{kind} #{i}" + (f" ({inner})" if inner else "")


def compare(real: dict[str, Any], sim: dict[str, Any], *, tol: float = 0.0,
            ignore: Sequence[str] = (), sections: Sequence[str] = SECTIONS) -> Iterator[Difference]:
    """Differences between two canonical views, in comparison order."""
    for sec in sections:
        if ignored(sec, ignore):
            continue
        if real.get(sec) is None and sim.get(sec) is None:
            continue
        if sec == "aircraft" and not aircraft_compared(real, sim):
            continue  # one side does not record aircraft (trace v1-v3)
        yield from _cmp(real.get(sec), sim.get(sec), sec, sec, "", tol, ignore, sec)


def _cmp(a: Any, b: Any, path: str, generic: str, label: str, tol: float, ignore: Sequence[str],
         section: str) -> Iterator[Difference]:
    if isinstance(a, dict) and isinstance(b, dict):
        keys = list(a) + [k for k in b if k not in a]
        for k in keys:
            if str(k).startswith("_"):
                continue
            g = f"{generic}.{k}"
            if ignored(g, ignore):
                continue
            if k not in a or k not in b:
                yield Difference(f"{path}.{k}", g, a.get(k, "<missing>"), b.get(k, "<missing>"), label)
                continue
            yield from _cmp(a[k], b[k], f"{path}.{k}", g, label, tol, ignore, section)
        return
    if isinstance(a, list) and isinstance(b, list):
        g = f"{generic}.*"
        sec = generic.rsplit(".", 1)[-1]
        for i, (x, y) in enumerate(zip(a, b)):
            lab = label
            if isinstance(x, dict) and isinstance(y, dict):
                lab = (label + " > " if label else "") + _label(sec, i, x, y)
            yield from _cmp(x, y, f"{path}[{i}]", g, lab, tol, ignore, section)
        if len(a) != len(b):
            extra = a[len(b)] if len(a) > len(b) else b[len(a)]
            yield Difference(f"{path}.length", f"{generic}.length", len(a), len(b),
                             f"first unmatched: {_fmt(extra)}")
        return
    if isinstance(a, tuple) and isinstance(b, tuple):
        if a != b:
            yield Difference(path, generic, a, b, label)
        return
    key = generic.rsplit(".", 1)[-1]
    if not close(a, b, tol, POS_ABS_TOL if (tol > 0 and key in POS_KEYS) else 0.0):
        yield Difference(path, generic, a, b, label)
