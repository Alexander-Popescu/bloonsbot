"""[kill.power_bait] A kill plan judged FRAGILE only because a reaction set that uses a power he holds held it.

E10 match 17 t7565 (r6): ``11xBlackSpaced1+5xPinkSpaced1|human|boost:exit`` $870, frozen 150/150, fragile; the deciding
set was ``tower_boost`` alone (146 of 150 lives). Against a set that spends one of his scarce powers the verdict is an
expected-value question, not a certainty. Pro data (``power_use.json`` ``defensive.by_category``): Tower 434 holders,
1.194 uses a holder, 86 % of them inside a rush window, 96 % of holders still hold a use at round 20 (they hoard);
``rush_profile.json`` ``rounds[r].rate`` 0.14-0.56: a pro faces about 5 rushes in a p50 19-round match and spends
1.19 Tower powers, so a given rush is answered by a Tower power with p ~0.24 (:data:`P_POWER_ANSWER`). A bait rush kills
with p ~0.76; otherwise it costs its price and burns one of his powers.

The rule (behaviour knob ``kill.power_bait``; absent: on wherever ``kill.resend`` is, as ``kill.trust_think``; quantile
knob ``kill.power_bait_q`` default "p50"): the think's best plan is fragile and every HELD / unresolved reaction set is
a power set (its name names ``tower_boost`` or ``red_hot_spikes``; any held ``income`` / ``sell_buy`` / ``pro:*`` /
joint ``all`` set: no bait), he holds that power now (uses left >= 1, ready), our free cash pays it now, no kill order
out, and its cost is at most ``max(pro rush cost quantile at this round, our economy per round)``
(:func:`cost_bound`; the economy is :func:`.econ.economy_parts`, the planner's "ours N/round"). It then goes out
through the robust kill's path (``SearchPlayer._start_kill``). Every power of the held sets spent / cooling: the plan
is a kill against his real answers, reported only (``robust in truth``).

Pure functions (:func:`classify`, :func:`cost_bound`, :func:`power_bait_on`) plus the adapter :func:`consider` the
player calls where a fragile kill verdict applies (``SearchPlayer._apply_due``)."""

from __future__ import annotations

import dataclasses
from typing import Any, Iterable, Mapping, Sequence

TOWER_BOOST = "TowerPower_Boost"
RED_HOT_SPIKES = "TrackPower_RedHotSpikes"
#: reaction-set name marker -> the power that set spends
POWER_MARKERS: tuple[tuple[str, str], ...] = (("tower_boost", TOWER_BOOST), ("red_hot_spikes", RED_HOT_SPIKES))
#: the chance a pro answers a given rush with a Tower power (1.19 Tower uses / ~5 rushes a p50 match; module docstring)
P_POWER_ANSWER = 0.24
DEFAULT_Q = "p50"
#: reaction verdicts that hold the plan (``"<verdict>:unaffordable"`` is dropped by the finder: not held)
HELD = ("held", "unresolved")


def set_powers(name: str) -> tuple[str, ...]:
    """The powers a reaction set spends (``"save+tower_boost"`` -> ``(TowerPower_Boost,)``; ``"income"`` -> ())."""
    n = str(name)
    return tuple(p for m, p in POWER_MARKERS if m in n)


def is_held(verdict: Any) -> bool:
    v = str(verdict or "")
    return not v.endswith(":unaffordable") and v.split(":", 1)[0] in HELD


def held_sets(reactions: Mapping[str, Any] | None) -> list[str]:
    """The reaction sets of a verdict that held it (``PlanVerdict.reactions``), in order."""
    return [str(k) for k, v in (reactions or {}).items() if is_held(v)]


def _power_rows(his_powers: Iterable[Any] | None) -> dict[str, tuple[int, float]]:
    """{power: (uses left, cooldown s)} from ``kill_scan.powers.them`` rows ([name, uses, cd]) or ``PowerView``s."""
    out: dict[str, tuple[int, float]] = {}
    for p in his_powers or ():
        if isinstance(p, (list, tuple)):
            name, uses, cd = p[0], p[1], p[2] if len(p) > 2 else 0.0
        else:
            name, uses, cd = getattr(p, "power", ""), getattr(p, "uses_left", 0), getattr(p, "ready_in", 0.0)
        out[str(name)] = (int(uses or 0), float(cd or 0.0))
    return out


def classify(reactions: Mapping[str, Any] | None, his_powers: Iterable[Any] | None) -> dict[str, Any]:
    """{bait, robust_truth, powers [(power, uses left)], held, reason} for a fragile verdict's reaction sets and his
    powers. ``bait``: the held sets are non-empty, all power sets, and he holds at least one of their powers ready;
    ``robust_truth``: power sets only, but every one of their powers is spent (0 uses) or cooling (cooldown > 0)."""
    held = held_sets(reactions)
    out: dict[str, Any] = {"bait": False, "robust_truth": False, "powers": [], "held": held, "reason": ""}
    if not held:
        out["reason"] = "no held reaction set"
        return out
    other = [s for s in held if not set_powers(s)]
    if other:
        out["reason"] = "non-power sets held: " + ", ".join(other)
        return out
    rows = _power_rows(his_powers)
    need: list[str] = []
    for s in held:
        need.extend(p for p in set_powers(s) if p not in need)
    if not rows:
        out["reason"] = "his powers unknown"
        return out
    live = [(p, rows[p][0]) for p in need if p in rows and rows[p][0] >= 1 and rows[p][1] <= 0.0]
    if live:
        out.update(bait=True, powers=live, reason="fragile only to " + ", ".join(p for p, _ in live))
        return out
    out.update(robust_truth=True, powers=[(p, rows.get(p, (0, 0.0))[0]) for p in need],
               reason="his " + ", ".join(f"{p} {'spent' if rows.get(p, (0, 0.0))[0] < 1 else 'cooling'}"
                                         for p in need))
    return out


def pro_rush_cost(round_: int, q: str = DEFAULT_Q, profile: Any = None) -> tuple[float | None, int | None]:
    """(the ``q`` cost of the pros' rushes at ``round_``, the profile round it came from) from ``rush_profile.json``
    (``profiles.load_profile``): the round itself, else the nearest round with rushes (the earlier on a tie)."""
    if profile is None:
        from bloonsim.decision.profiles import load_profile

        profile = load_profile()
    rounds = getattr(profile, "rounds", None) or {}
    have = [r for r, row in rounds.items() if (row.get("cost") or {}).get(q) is not None
            and int((row.get("cost") or {}).get("n", 1) or 0) > 0]
    if not have:
        return None, None
    r = min(have, key=lambda x: (abs(int(x) - int(round_)), int(x)))
    return float(rounds[r]["cost"][q]), int(r)


def cost_bound(round_: int, economy: float | None, q: str = DEFAULT_Q, profile: Any = None
               ) -> tuple[float, float | None, int | None]:
    """(bound, pro quantile cost, its round): ``max(pro rush cost quantile q at round_, our economy per round)``."""
    pro, r = pro_rush_cost(round_, q, profile)
    return max(float(pro or 0.0), float(economy or 0.0)), pro, r


def power_bait_on(behaviour: Mapping[str, Any] | None) -> bool:
    """Behaviour key ``kill.power_bait``; absent, on wherever ``kill.resend`` is (pro.json), as ``kill.trust_think``."""
    b = behaviour or {}
    v = b.get("kill.power_bait")
    return bool(b.get("kill.resend", False)) if v is None else bool(v)


def _pw(powers: Sequence[tuple[str, int]]) -> tuple[str, str]:
    names = " / ".join(p.split("_", 1)[-1] if "_" in p else p for p, _ in powers)
    return names, " / ".join(str(int(n)) for _, n in powers)


def _once(player: Any, obs: Any, key: str, kind: str) -> bool:
    """True the first time ``(kind, key)`` is seen this round (one line per plan key per round)."""
    seen = player.__dict__.setdefault("_power_bait_seen", set())
    k = (int(getattr(obs, "round", 0) or 0), kind, str(key))
    if k in seen:
        return False
    seen.add(k)
    return True


def consider(player: Any, obs: Any, res: Any) -> bool:
    """[kill.power_bait] The adapter at a fragile kill verdict's apply (``SearchPlayer._apply_due``, no kill order
    out, no unverified rush on our field): sends ``res.fragile`` through ``player._start_kill`` when the rule fires
    (True when an order was made), else logs the held / robust-in-truth line once per plan key per round."""
    from bloonsim.decision.actions import rule_note

    b = getattr(player, "behaviour", None) or {}
    v = getattr(res, "fragile", None)
    if v is None or not power_bait_on(b) or getattr(player, "_kill", None) is not None \
            or getattr(player, "_kill_pending", None) is not None:
        return False
    c = classify(getattr(v, "reactions", None), getattr(obs.opponent, "powers", None))
    key, cost = str(v.plan.key), float(v.cost)
    if c["robust_truth"]:
        if _once(player, obs, key, "truth"):
            rule_note(player, obs, "kill.power_bait", f"{key} robust in truth: {c['reason']}")
        return False
    lives = getattr(obs.opponent, "lives", None)
    if not c["bait"] or (lives is not None and int(getattr(v, "lives_taken", 0) or 0) < int(lives)):
        return False
    free = float(obs.me.cash or 0.0) - sum(float(p.cost) for p in getattr(player, "_pending", ()) or ())
    if cost > free + 1e-6:
        return False
    from bloonsim.decision import econ as E

    rnd = int(obs.round)
    try:
        economy = float(E.economy_parts(player._my_towers(obs), obs.me.income, player._gd_(), rnd)["total"])
    except Exception:  # noqa: BLE001 - no board / game data: the pro quantile alone bounds it
        economy = 0.0
    q = str(b.get("kill.power_bait_q", DEFAULT_Q) or DEFAULT_Q)
    bound, pro, pr = cost_bound(rnd, economy, q)
    names, counts = _pw(c["powers"])
    pro_txt = f"${pro:,.0f}" if pro is not None else "n/a"
    if cost > bound + 1e-6:
        if _once(player, obs, key, "held"):
            rule_note(player, obs, "kill.power_bait", f"{key} ${cost:.0f} fragile only to his {names} ({counts} left) "
                                                      f"held: cost above pro {q} rush {pro_txt} at r{pr} and economy "
                                                      f"${economy:,.0f}/round")
        return False
    bres = dataclasses.replace(res, verdict="kill", best=v)
    player._start_kill(obs, bres)
    k = getattr(player, "_kill", None)
    if k is None or str(getattr(k, "label", "")) != key:
        return False  # the robust path's own checks declined it (its line says why)
    # the send-time re-check re-forks every robust set, the power set included, and would drop the bait by
    # construction: the order is marked re-checked (the think that judged it is this decision's)
    player.__dict__.setdefault("_kill_rechecked", set()).add((str(k.label), int(k.created)))
    rule_note(player, obs, "kill.power_bait", f"sent {key} ${cost:.0f} fragile only to his {names} ({counts} left): "
                                              f"cost <= pro {q} rush {pro_txt} at r{pr} / economy ${economy:,.0f}/round;"
                                              f" p(power answer) ~{P_POWER_ANSWER:.2f}")
    return True
