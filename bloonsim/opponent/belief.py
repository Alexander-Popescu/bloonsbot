"""The online belief over defender types (PLAN §3B, SPEC §2.2 ``belief.py``).

A categorical over the fitted types (:mod:`.types`), updated on every observable act or non-act of his: a purchase,
sell, ability or power inside our rush window (likelihood = the type's latency density at the observed delay x the
family match), a boost / power outside one (family match only), or silence past the p75 of the latency with our
rush still on (``1 - cdf``). Each update is tempered (``TEMPERATURE``) and mixed toward the prior (``PRIOR_MIX``),
so one observation never collapses it: every type keeps at least ``PRIOR_MIX x prior``."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Iterable, Mapping

from bloonsim.opponent.types import DefenderType, band_of

TEMPERATURE = 0.5
PRIOR_MIX = 0.10
SUPPORT_MIN = 0.05
SUPPORT_MAX = 3
#: family match factors (SPEC §2.2): the type's preferred family, another family it uses, a family it never uses
FAMILY_MATCH = (1.0, 0.3, 0.05)
#: floor of a silence likelihood (1 - cdf): a long silence never zeroes a type
SILENCE_FLOOR = 1e-3
#: observed kinds that carry a reaction (the rush kind of :func:`events_from` carries none)
ACT_KINDS = ("purchase", "sell", "boost", "power", "ability")
#: kinds that update outside a rush window
FREE_KINDS = ("boost", "power")


@dataclass(frozen=True)
class ObservedEvent:
    tick: int
    kind: str   # "purchase"|"sell"|"boost"|"power"|"ability"|"silence" (+ "rush": his rush seen on our field, no update)
    family: str | None = None
    delay_ticks: int | None = None   # ticks since the first spawn of our rush on his field (None: outside a window)
    spend: float | None = None
    round: int = 0
    cls: str | None = None           # the threat class of our rush (dataset_tables.FAMILIES), when known


#: a family is "preferred" by a type when it is at least this share of the type's first acts (its fitted centroid's
#: ``first_<family>``; without a centroid: the type's first family)
PREFERRED_MIN = 0.25


def family_factor(t: DefenderType, family: str | None) -> float:
    if not family:
        return 1.0
    fam = tuple(t.family)
    if fam[:1] == ("none",):
        return FAMILY_MATCH[2]
    cen = t.centroid or {}
    if (cen and float(cen.get(f"first_{family}", 0.0)) >= PREFERRED_MIN) or (not cen and fam and family == fam[0]):
        return FAMILY_MATCH[0]
    if family in fam:
        return FAMILY_MATCH[1]
    return FAMILY_MATCH[2]


class Belief:
    def __init__(self, types: tuple[DefenderType, ...], *, prior: dict[str, float] | None = None) -> None:
        self.types: dict[str, DefenderType] = {t.name: t for t in types}
        raw = {n: float((prior or {}).get(n, t.prior) if prior is not None else t.prior)
               for n, t in self.types.items()}
        s = sum(max(0.0, v) for v in raw.values())
        n = max(1, len(raw))
        self.prior: dict[str, float] = {k: (max(0.0, v) / s if s > 0 else 1.0 / n) for k, v in raw.items()}
        self.p: dict[str, float] = dict(self.prior)
        self.n_events = 0
        self.last: ObservedEvent | None = None
        #: rush window (its first-spawn tick) -> "act" | "silence": the latency term applies once per window
        self._windows: dict[int, str] = {}

    # ---- likelihoods ----
    def likelihoods(self, ev: ObservedEvent) -> dict[str, float] | None:
        """``L_i(ev)`` per type, or None when ``ev`` carries no information about the type."""
        band = band_of(ev.round)
        if ev.kind == "silence":
            if ev.delay_ticks is None:
                return None
            start = int(ev.tick) - int(ev.delay_ticks)
            if start in self._windows:
                return None
            d = int(ev.delay_ticks)
            p75 = sorted(t.latency_q(band, ev.cls, 0.75) for t in self.types.values())
            if not p75 or d < p75[len(p75) // 2]:
                return None  # not yet past the median type's p75: no update (and the window stays open)
            out = {}
            for n, t in self.types.items():
                if d >= t.latency_q(band, ev.cls, 0.75):
                    out[n] = max(SILENCE_FLOOR, 1.0 - t.latency_of(band, ev.cls).cdf(d))
                else:
                    out[n] = 1.0
            self._windows[start] = "silence"
            return out
        if ev.kind not in ACT_KINDS:
            return None
        if ev.delay_ticks is None:  # outside a rush window: only a boost / power says anything
            if ev.kind not in FREE_KINDS:
                return None
            return {n: family_factor(t, ev.family) for n, t in self.types.items()}
        start = int(ev.tick) - int(ev.delay_ticks)
        first = self._windows.get(start) != "act"
        if first:
            self._windows[start] = "act"
        out = {}
        for n, t in self.types.items():
            lat = t.latency_of(band, ev.cls).pdf(max(1, int(ev.delay_ticks))) if first else 1.0
            out[n] = lat * family_factor(t, ev.family)
        return out

    def update(self, ev: ObservedEvent) -> None:
        """``p_i <- (p_i * L_i(ev)) ** TEMPERATURE``, renormalised, then mixed ``PRIOR_MIX`` toward the prior."""
        L = self.likelihoods(ev)
        if L is None:
            return
        post = {n: (self.p[n] * max(0.0, L.get(n, 1.0))) ** TEMPERATURE for n in self.p}
        s = sum(post.values())
        if s <= 0:
            return
        self.p = {n: (1.0 - PRIOR_MIX) * (post[n] / s) + PRIOR_MIX * self.prior[n] for n in self.p}
        self.n_events += 1
        self.last = ev

    def update_all(self, evs: Iterable[ObservedEvent]) -> None:
        for ev in evs:
            self.update(ev)

    def top(self) -> str:
        return max(sorted(self.p), key=lambda n: self.p[n])

    def support(self, max_types: int = SUPPORT_MAX) -> tuple[tuple[str, float], ...]:
        """Types with ``p >= SUPPORT_MIN``, the top ``max_types``, weights renormalised (the top type when none
        reaches the floor)."""
        rows = sorted(self.p.items(), key=lambda kv: (-kv[1], kv[0]))
        keep = [kv for kv in rows if kv[1] >= SUPPORT_MIN][:max(1, int(max_types))] or rows[:1]
        s = sum(v for _, v in keep)
        return tuple((n, v / s) for n, v in keep)

    def row(self, tick: int) -> dict:
        return {"tick": int(tick), "p": {n: round(v, 6) for n, v in sorted(self.p.items())},
                "n_events": self.n_events, "last": None if self.last is None else asdict(self.last)}

    def to_log(self, tick: int | None = None) -> dict:
        """The decision log's belief row (:meth:`row`; ``tick`` default the last event's)."""
        return self.row(tick if tick is not None else (self.last.tick if self.last is not None else 0))


# ------------------------------------------------------------------------------------------------------------------
# events from the observation
# ------------------------------------------------------------------------------------------------------------------

def eco_wave(bloonset: Any, camo: Any = False, regrow: Any = False, bloon: Any = "") -> bool:
    """A pure eco wave by the project's own definition (``reactions.ECO_GROUP_SETS``, no camo / regrow; the
    eco_stream.json "pure eco" rule): never a rush (2026-11-06 park r2: the meta opponent's RedGroup1 eco stream read
    as a rush on the field made the v2 planner sell its only farm)."""
    from bloonsim.decision.reactions import ECO_GROUP_SETS

    if str(bloonset or "") not in ECO_GROUP_SETS:
        return False
    if bool(camo) or bool(regrow):
        return False
    b = str(bloon or "")
    return "Camo" not in b and "Regrow" not in b and "Regen" not in b


def rush_events_from(obs: Any) -> list[tuple[int, str, str]]:
    """[W2 belief fix 6] His rush waves seen on OUR field in ``obs``: ``(first spawn tick, bloonset, bloon)`` of each
    ``own_field_sends`` entry that is not a pure eco wave (:func:`eco_wave`). His send messages (``ms.network``
    ``sent_wave``, the mirror's queue) are never a rush event: a wave counts once its bloons are on our track."""
    out: list[tuple[int, str, str]] = []
    for ent in (getattr(obs, "own_field_sends", None) or ()) if obs is not None else ():
        try:
            tick, bloonset, bloon = int(ent[0]), str(ent[1]), str(ent[2])
        except (TypeError, IndexError, ValueError):
            continue
        if not eco_wave(bloonset, False, False, bloon):
            out.append((tick, bloonset, bloon))
    return out


def _kind(ev: Any) -> str:
    k = getattr(ev, "kind", "")
    return str(getattr(k, "value", k))


def _power_family(power: str, category: str) -> tuple[str, str] | None:
    """(kind, family) of his power use; None for an attack power (Bloon / Economy / Sabotage category)."""
    if power == "TowerPower_Boost":
        return "boost", "boost"
    if power.startswith("TrackPower_") or category == "Track":
        return "power", "spikes"
    if power.startswith("TowerPower_") or category == "Tower":
        return "power", "ability"
    return None


def events_from(obs_prev: Any, obs: Any, *, rush_first_spawn: int | None, gd: Any) -> list[ObservedEvent]:
    """His observable acts in ``obs.events`` (``tower_placed`` / ``tower_upgraded`` / ``tower_sold`` /
    ``power_activated`` / ``ability_used``; eco-tower purchases are economy, never a reaction), with their delay
    since ``rush_first_spawn`` (our rush's first spawn on his field; None: no window), a ``silence`` event when our
    rush is on and he did nothing in this observation, and one ``rush`` event for the earliest new non-eco wave of
    his on our field (``own_field_sends``). ``obs_prev`` is unused today (the caller passes each observation's own
    events window); kept for the SPEC signature."""
    from bloonsim.decision.reactions import ECO_TOWERS
    from bloonsim.trace.dataset_tables import family_of

    him = int(getattr(getattr(obs, "opponent", None), "index", 1 - int(getattr(obs, "player", 0))))
    rnd = int(getattr(obs, "round", 0) or 0)
    board = {int(t.id): str(t.type_name) for t in getattr(getattr(obs, "opponent_board", None), "towers", ()) or ()}
    out: list[ObservedEvent] = []
    acted = False

    def delay(t: int) -> int | None:
        if rush_first_spawn is None or t < int(rush_first_spawn):
            return None
        return int(t) - int(rush_first_spawn)

    for e in getattr(obs, "events", ()) or ():
        if getattr(e, "player", None) != him:
            continue
        k = _kind(e)
        data: Mapping[str, Any] = getattr(e, "data", {}) or {}
        t = int(getattr(e, "tick", 0))
        kind = fam = None
        spend = None
        if k == "tower_placed":
            if str(data.get("type")) in ECO_TOWERS:
                continue
            kind, fam, spend = "purchase", "new_tower", data.get("cost")
        elif k == "tower_upgraded":
            if board.get(int(data.get("tower_id", -1))) in ECO_TOWERS:
                continue
            kind, fam, spend = "purchase", "upgrade", data.get("cost")
        elif k == "tower_sold":
            kind, fam, spend = "sell", "sell_farm", -float(data.get("value") or 0.0)
        elif k == "ability_used":
            kind, fam = "ability", "ability"
        elif k == "power_activated":
            pf = _power_family(str(data.get("power", "")), str(data.get("category", "")))
            if pf is None:
                continue
            kind, fam = pf
        else:
            continue
        acted = acted or delay(t) is not None
        out.append(ObservedEvent(tick=t, kind=kind, family=fam, delay_ticks=delay(t),
                                 spend=None if spend is None else float(spend), round=rnd))
    if rush_first_spawn is not None and not acted and int(obs.tick) >= int(rush_first_spawn):
        out.append(ObservedEvent(tick=int(obs.tick), kind="silence", delay_ticks=int(obs.tick) - int(rush_first_spawn),
                                 round=rnd))
    new = [row for row in getattr(obs, "own_field_sends", ()) or ()
           if len(row) >= 6 and row[5] and not eco_wave(row[1], bloon=row[2])]
    if new:
        row = min(new, key=lambda r: int(r[0]))
        out.append(ObservedEvent(tick=int(row[0]), kind="rush", family=family_of(str(row[2])), round=rnd))
    return out
