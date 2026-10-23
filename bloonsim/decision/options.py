"""Margin options: the policy's choice set over the action layer (branch ``train-macro``; G4 plan §3.7, §4.3-§4.5;
``docs/ALPHAGO_METHODS_SCOPING_2026-10-19.md`` §2b; ``docs/training/MACRO.md``).

The exact rungs of :class:`~.actions.PriorityArbiter` stay first and in their order (1 reaction, 2 fix hold / buy,
3 kill order in progress). When none of them holds or spends this decision's free cash (the arbiter's ``why == ""``
path, or a save-for-kill hold offered) the **margin** is reached and an option governs rungs 4-6:

| kind | internal policy | terminates | gate |
|---|---|---|---|
| ``line_eco`` (index 0, always valid) | the line step, then the eco window's sends above R(t) (today's rungs 5-6) | next payout | none |
| ``eco:<bloonset>`` (top 3 ranked eco options) | eco sends of that bloonset only, no line step | next payout | the eco licence |
| ``line`` | the line step, the rest of the cash held | step bought, or 2 payouts | the line's prior |
| ``build:<label>`` (<= 3) | :class:`~.actions.BuildAction` (one action per decision, the cost held) | bought, or 2 payouts | ``GATE`` |
| ``bank:<k>`` (k in 1, 3) | hold everything | k payouts | none |
| ``save:<plan>`` (only while the kill curve's hold exists) | today's rung 4 | the hold's own end | the curve's verdict |

This module holds the pure parts: the :class:`Option` rows, the :func:`option_mask` (initiation; cheap, forkless; a
masked option is not a refusal), the payout clock of the terminations, the :class:`MarginState` of the running
option, the policy protocol (:class:`MarginPolicy`, §4.5) and :class:`PriorityPolicy` (the priority-equivalent
option: ``save`` when offered, else ``line_eco``). The enumeration from a player's decision state is
:func:`enumerate_options`; the arbiter is :class:`~.actions.MarginArbiter`.

Determinism: Observation, the player's decision state and numpy float32 only; no wall time, no randomness.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, Sequence

import numpy as np

if TYPE_CHECKING:
    from bloonsim.match.observation import Observation

#: the policy's option slots per boundary (§4.4 ``MAX_OPTIONS``)
MAX_OPTIONS = 10
#: the option kinds in the order of the ``o1`` kind one-hot (§4.3)
OPTION_KINDS: tuple[str, ...] = ("line_eco", "eco", "line", "build", "bank", "save")
KIND_INDEX: dict[str, int] = {k: i for i, k in enumerate(OPTION_KINDS)}
#: ``bank:<k>`` payouts offered
BANK_PAYOUTS: tuple[int, ...] = (1, 3)
#: eco options offered (the top of the ranked eco list)
ECO_OPTIONS = 3
#: build options offered (one less while a save-for-kill hold is offered: the slots stay <= MAX_OPTIONS)
BUILD_OPTIONS = 3
#: payouts after which ``line`` / ``build`` end unbought
LINE_PAYOUTS = 2
BUILD_PAYOUTS = 2
#: ticks per payout when no belief schedule is known (6 s at 60 ticks / s)
PAYOUT_TICKS = 360
#: the boundary reasons (``DecisionRecord.margin.boundary``)
BOUNDARIES = ("start", "terminated", "preempted", "rush_event", "kill_hold", "threat_status", "invalid")


@dataclass(frozen=True, slots=True)
class Option:
    """One margin option. ``key`` is unique within a boundary (``line_eco``, ``eco:Pink``, ``line:7``,
    ``build:<label>``, ``bank:3``, ``save:<plan key>``); ``cost`` what it spends or holds from this decision's free
    cash (0 for ``line_eco`` / ``bank``). Kind-specific: ``bloonset`` / ``income`` / ``occupancy_s`` (eco),
    ``actions`` / ``label`` / ``counter`` / ``is_upgrade`` / ``tier_after`` / ``lives_margin`` (build), ``payouts``
    (bank), ``plan_rbe`` / ``payouts`` (save: the hold's level), ``step_index`` / ``steps`` / ``urgent`` /
    ``is_defence`` (line)."""

    kind: str
    key: str
    cost: float = 0.0
    bloonset: str = ""
    income: float = 0.0
    occupancy_s: float = 0.0
    actions: tuple[Any, ...] = ()
    label: str = ""
    counter: bool = False
    is_upgrade: bool = False
    tier_after: int = 0
    lives_margin: float = 0.0
    payouts: int = 0
    plan_rbe: float = 0.0
    step_index: int = 0
    steps: int = 0
    urgent: bool = False
    is_defence: bool = False

    @property
    def gated(self) -> bool:
        """Needs the ``GATE`` verdict before it is taken (``build:*``)."""
        return self.kind == "build"

    def row(self, mask: bool, logit: float | None, gate: dict[str, Any] | None = None) -> dict[str, Any]:
        """The ``DecisionRecord.margin.options[]`` row (§4.4)."""
        lg = None if logit is None or not np.isfinite(logit) else round(float(logit), 4)
        return {"kind": self.kind, "key": self.key, "cost": round(float(self.cost), 2), "mask": bool(mask),
                "gate": gate, "logit": lg}


@dataclass(frozen=True, slots=True)
class GateVerdict:
    """``SearchPlayer._gate_check``'s answer: ``ok`` iff the last applied report is complete and every gate plan
    holds with the option's actions bought at the fork point (no cash bonus: the post-option state)."""

    ok: bool
    reason: str
    query_id: str = ""
    forks: int = 0
    plans: tuple[str, ...] = ()
    cached: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"ok": bool(self.ok), "reason": self.reason, "query_id": self.query_id, "forks": int(self.forks)}


# ------------------------------------------------------------------------------------------------------------------
# the payout clock
# ------------------------------------------------------------------------------------------------------------------

def payout_after(payouts: Sequence[int], start: int, k: int = 1) -> int:
    """The ``k``-th payout tick strictly after ``start`` (the belief's payout schedule; without one every
    :data:`PAYOUT_TICKS`)."""
    k = max(1, int(k))
    if payouts:
        later = [int(t) for t in payouts if int(t) > int(start)]
        if len(later) >= k:
            return later[k - 1]
        last = later[-1] if later else int(start)
        return last + (k - len(later)) * PAYOUT_TICKS
    return int(start) + k * PAYOUT_TICKS


def option_end(opt: Option, payouts: Sequence[int], start: int) -> int | None:
    """The tick the option ends at by the clock (None: ends by its own event only, ``save``)."""
    if opt.kind in ("line_eco", "eco"):
        return payout_after(payouts, start, 1)
    if opt.kind == "line":
        return payout_after(payouts, start, LINE_PAYOUTS)
    if opt.kind == "build":
        return payout_after(payouts, start, BUILD_PAYOUTS)
    if opt.kind == "bank":
        return payout_after(payouts, start, max(1, opt.payouts))
    return None


# ------------------------------------------------------------------------------------------------------------------
# the running option
# ------------------------------------------------------------------------------------------------------------------

@dataclass(slots=True)
class MarginState:
    """The running option of a :class:`~.actions.MarginArbiter` (one per player): the option, its start tick, its
    clock end, the boundary that started it, the threat status and kill-hold key seen at the start (a change is a
    boundary), the line step index at the start (``line`` ends when it moves), the boundary count."""

    running: Option | None = None
    started: int = 0
    ends: int | None = None
    reason: str = ""
    status: str = ""
    hold_key: str | None = None
    line_index: int | None = None
    boundaries: int = 0
    decisions: int = 0
    last: dict[str, Any] | None = None
    done: dict[str, Any] = field(default_factory=dict)


# ------------------------------------------------------------------------------------------------------------------
# the policy protocol (§4.5)
# ------------------------------------------------------------------------------------------------------------------

class MarginPolicy(Protocol):
    name: str
    model_hash: str

    def score(self, x: np.ndarray, ox: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray | None]:
        """x float32[F], ox float32[K, G], mask bool[K] -> (logits float32[K], -inf where not mask; value
        float32[2] = (p_win, lives60) or None). Deterministic, numpy float32."""
        ...


class PriorityPolicy:
    """The priority-equivalent policy: ``save`` when it is offered and valid, else ``line_eco`` (logit 0); every
    other valid option -1; masked options -inf. Reads only the kind one-hot of the option features (the first
    ``len(OPTION_KINDS)`` columns of ``o1``)."""

    name = "priority"
    model_hash = ""

    def score(self, x: np.ndarray, ox: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, None]:
        k = int(mask.shape[0])
        logits = np.full(k, -np.inf, dtype=np.float32)
        logits[mask] = np.float32(-1.0)
        best = priority_index(ox, mask)
        logits[best] = np.float32(0.0)
        return logits, None


def priority_index(ox: np.ndarray, mask: np.ndarray) -> int:
    """The index of the priority-equivalent option: the first valid ``save`` row, else 0 (``line_eco``)."""
    save = KIND_INDEX["save"]
    for i in range(int(mask.shape[0])):
        if mask[i] and ox.shape[1] > save and ox[i, save] > 0.5:
            return i
    return 0


def argmax_choice(logits: np.ndarray, mask: np.ndarray) -> int:
    """The highest logit among valid options (ties: the lowest index); 0 when none is valid."""
    best, bv = 0, -np.inf
    for i in range(int(mask.shape[0])):
        if not mask[i]:
            continue
        v = float(logits[i])
        if v > bv:
            best, bv = i, v
    return best


def log_softmax(logits: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Masked log-softmax in float64 then float32 (-inf off the mask)."""
    z = np.where(mask, logits.astype(np.float64), -np.inf)
    m = float(np.max(z)) if np.any(mask) else 0.0
    e = np.where(mask, np.exp(z - m), 0.0)
    s = float(e.sum()) or 1.0
    return np.where(mask, z - m - np.log(s), -np.inf).astype(np.float32)


# ------------------------------------------------------------------------------------------------------------------
# enumeration and the mask
# ------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class MarginInputs:
    """What the mask reads from the decision: the free cash after the exact holds (``free``), that after the eco
    rung's reserves too (``eco_free``), the queue capacity, the eco licence and whether the eco window is open."""

    free: float
    eco_free: float
    queue_cap: int
    eco_licence: bool
    eco_open: bool
    line_open: bool


def option_mask(opts: Sequence[Option], m: MarginInputs) -> np.ndarray:
    """Initiation (§3.7 "Mask and gate"): ``line_eco``, ``bank`` and an offered ``save`` always; ``line`` when its
    step's budget-free triggers allow it; ``eco:*`` under the eco licence, the window open, a free queue slot and
    its price within the free cash above the reserves; ``build:*`` affordable from the free cash. Length
    :data:`MAX_OPTIONS` (padding False)."""
    out = np.zeros(MAX_OPTIONS, dtype=bool)
    for i, o in enumerate(opts[:MAX_OPTIONS]):
        if o.kind in ("line_eco", "bank", "save"):
            ok = True
        elif o.kind == "line":
            ok = bool(m.line_open)
        elif o.kind == "eco":
            ok = bool(m.eco_licence and m.eco_open and m.queue_cap > 0 and o.cost > 0
                      and o.cost <= m.eco_free + 1e-9)
        elif o.kind == "build":
            ok = bool(o.actions) and o.cost <= m.free + 1e-9
        else:
            ok = False
        out[i] = ok
    return out


def enumerate_options(obs: "Observation", c: Any, *, save: Any = None, builds: Sequence[Option] = (),
                      knowledge: Any = None, n_steps: int = 0, defence_step: bool = False) -> list[Option]:
    """The options of a boundary in slot order: ``line_eco``, ``save`` (when offered), ``line`` (a next step
    exists), the top :data:`ECO_OPTIONS` eco options of the candidate list, ``builds`` (at most
    :data:`BUILD_OPTIONS`, one less with ``save``), ``bank:1``, ``bank:3``; cut to :data:`MAX_OPTIONS`.

    ``c``: the decision's ``actions.Candidates``; ``save``: the offered save-for-kill ``HoldAction`` (or None);
    ``builds``: the player's build options (``SearchPlayer._margin_builds``)."""
    out: list[Option] = [Option(kind="line_eco", key="line_eco")]
    if save is not None:
        out.append(Option(kind="save", key=f"save:{save.source}", cost=float(save.amount),
                          payouts=int(getattr(save, "level", 0) or 0)))
    line = getattr(c, "line", None)
    if line is not None:
        cost = line.cost(obs, knowledge) if knowledge is not None else None
        out.append(Option(kind="line", key=f"line:{line.index}", cost=float(cost or 0.0), step_index=int(line.index),
                          steps=int(n_steps), urgent=bool(line.urgent), is_defence=bool(defence_step)))
    eco = getattr(c, "eco", None)
    if eco is not None:
        menu = {o.bloonset: o for o in obs.send_menu}
        occ = getattr(knowledge, "send_occupancy_s", {}) if knowledge is not None else {}
        for bs in eco.bloonsets[:ECO_OPTIONS]:
            opt = menu.get(bs)
            if opt is None:
                continue
            out.append(Option(kind="eco", key=f"eco:{bs}", cost=float(opt.cost), bloonset=bs,
                              income=float(opt.income_change), occupancy_s=float(occ.get(bs, 1.0))))
    nb = BUILD_OPTIONS - (1 if save is not None else 0)
    out.extend(list(builds)[:nb])
    for k in BANK_PAYOUTS:
        out.append(Option(kind="bank", key=f"bank:{k}", payouts=k))
    return out[:MAX_OPTIONS]


__all__ = ["BANK_PAYOUTS", "BOUNDARIES", "BUILD_OPTIONS", "ECO_OPTIONS", "GateVerdict", "KIND_INDEX", "MAX_OPTIONS",
           "MarginInputs", "MarginPolicy", "MarginState", "OPTION_KINDS", "Option", "PriorityPolicy",
           "argmax_choice", "enumerate_options", "log_softmax", "option_end", "option_mask", "payout_after",
           "priority_index"]
