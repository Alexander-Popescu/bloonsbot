"""S6, the "longer play" test (``docs/league/SEARCH_V2.md`` §9.3, brief S6).

When a recording's position P is worse than a line X at the end of the window (T(k+1) here: the window's stages end
at the start of the next round) but his line wins later, the difference is explained by a later defence or rush he
was paying for. For the recording P (the pro in the seat, his recorded line replayed from the round-1 start with the
same sends received) and the line X (the search's best line at P's lives, else its best on FW near):

* ``ahead_now``: X's vector dominates P's at the window's end (the verdict's test);
* ``P_repaid[m]`` for m = 1, 2: P's realised vector at the end of round k+m is not dominated by any triple of X's
  bound (``bound.Bound.node`` from X's end state over rounds k+1..k+m, the opponent's logged sends of those rounds
  submitted): X cannot be ahead of P any more by then;
* ``longer_play`` = ``ahead_now`` and some ``P_repaid[m]``: the deficit was an investment that came back;
* ``pro_paid_later`` = P ahead at T(k+1) and his own lives fall later (he paid in lives; listed with when);
* the evidence of a longer play: each of P's purchases of rounds <= k removed in turn from his line (with the moves
  on that tower), the window replayed: the lives at T(k+1) unchanged = "bought for later", and what it held later
  (P's lives with and without it at the end of round k+m).

All vectors are the search's own measure (``Search2.vec_of`` at each stage: lives, FW near, FW end with the liquid
moved to the stage's common tick).
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence


def dominates(a: Sequence[float], b: Sequence[float], tol: float = 1e-6) -> bool:
    return all(float(x) >= float(y) - tol for x, y in zip(a[:3], b[:3])) and \
        any(float(x) > float(y) + tol for x, y in zip(a[:3], b[:3]))


def _replay(s: Any, rows: Sequence[tuple], opp_rows: Sequence[tuple], upto: int) -> Any:
    """P's rows of rounds <= ``upto`` replayed on a clone of the root with the opponent's logged rows of the rounds
    after the window submitted (the root holds those of the window): the end node of stage ``upto``."""
    from ladder_lib.search2 import Node

    c = s.root.clone()
    for at, rnd, _sl, _q, a in opp_rows:
        if s.j_window < int(rnd) <= upto and int(at) >= int(c.tick):
            c.submit(s.opp, a, at_tick=int(at))
    for at, rnd, _sl, _q, a in rows:
        if int(rnd) <= upto:
            c.submit(s.me, a, at_tick=max(int(at), int(c.tick)))
    n = Node(c, [])
    s._step(n, 60000)
    if not s._ended(n):
        n.done, n.T = True, int(c.tick)
    s._observe(n)
    return n


def classify(s: Any, k: int, pro_rows: Sequence[tuple], opp_rows: Sequence[tuple], X: Any,
             x_vec: Sequence[float], m_max: int = 2) -> dict[str, Any]:
    """The S6 test for one recording and one line (module docstring). ``s`` is the Search2 of the window (its root,
    measure and bound); ``X`` the line's end node at T(k+1); ``pro_rows`` P's rows to round k + ``m_max``;
    ``opp_rows`` the opponent's logged rows to round k + ``m_max``."""
    from ladder_lib.search2 import Node

    s.j_window = int(k)
    out: dict[str, Any] = {"k": int(k), "X_vector": list(x_vec), "P": {}, "X_bound": {}, "P_repaid": {}}
    lives_p: dict[int, int] = {}
    pv: dict[int, list] = {}
    for m in range(0, int(m_max) + 1):
        r = int(k) + m
        if r + 1 not in s.T_main:
            out["P"][str(r)] = None
            continue
        s.set_stage(r)
        n = _replay(s, pro_rows, opp_rows, r)
        pv[r] = list(s.vec_of(n))
        lives_p[r] = int(pv[r][0])
        out["P"][str(r)] = pv[r]
        if m == 0:
            continue
        # X's bound over rounds k+1..k+m from its end state, the opponent's sends of those rounds submitted
        x = s.start_node(X)
        for at, rnd, _sl, _q, a in opp_rows:
            if int(k) < int(rnd) <= r and int(at) >= int(x.r.tick):
                x.r.submit(s.opp, a, at_tick=int(at))
        s._observe(x)
        if s.bound is None:
            out["X_bound"][str(r)] = None
            continue
        st, s.bound.staircase = s.bound.staircase, []
        ub = [list(t) for t in s.bound.node(x)]
        s.bound.staircase = st
        out["X_bound"][str(r)] = ub
        out["P_repaid"][str(r)] = not any(all(float(t[i]) >= float(pv[r][i]) - 1e-6 for i in range(3)) for t in ub)
    pk = pv.get(int(k))
    out["ahead_now"] = None if pk is None else dominates(x_vec, pk)
    out["P_ahead_now"] = None if pk is None else dominates(pk, x_vec)
    out["longer_play"] = bool(out["ahead_now"]) and any(bool(v) for v in out["P_repaid"].values())
    later = {r: lv for r, lv in lives_p.items() if r > int(k)}
    out["pro_paid_later"] = bool(out["P_ahead_now"]) and pk is not None and \
        any(lv < int(pk[0]) for lv in later.values())
    out["pro_lives_by_round"] = {str(r): lv for r, lv in sorted(lives_p.items())}
    # the evidence: P's purchases of rounds <= k removed one at a time
    ev = []
    if out["longer_play"] or out["pro_paid_later"]:
        s.set_stage(int(k))
        base = lives_p.get(int(k))
        buys = [i for i, x_ in enumerate(pro_rows) if int(x_[1]) <= int(k)
                and type(x_[4]).__name__ in ("PlaceTower", "UpgradeTower")]
        _n, ids = s.record_replay(pro_rows)  # the tower ids his placements got (the rows' later moves name them)
        for i in buys:
            a = pro_rows[i][4]
            drop = {i}
            tid = None
            if type(a).__name__ == "UpgradeTower":
                tid = int(a.tower_id)
            else:
                tid = next((t_ for t_, (ty, x0, y0) in ids.items() if ty == str(a.tower)
                            and abs(x0 - float(a.x)) <= 0.5 and abs(y0 - float(a.y)) <= 0.5), None)
            if tid is not None:
                drop |= {j_ for j_, y in enumerate(pro_rows) if j_ > i and getattr(y[4], "tower_id", None) == tid}
            rows2 = [y for j_, y in enumerate(pro_rows) if j_ not in drop]
            s.set_stage(int(k))
            n2 = _replay(s, rows2, opp_rows, int(k))
            lv_k = max(0, int(n2.r.lives(s.me)))
            item = {"tick": int(pro_rows[i][0]), "act": type(a).__name__, "detail": repr(a)[:80],
                    "lives_window_with": base, "lives_window_without": lv_k,
                    "bought_for_later": base is not None and lv_k >= int(base)}
            later_l = {}
            for m in range(1, int(m_max) + 1):
                r = int(k) + m
                if r + 1 not in s.T_main:
                    continue
                s.set_stage(r)
                n3 = _replay(s, rows2, opp_rows, r)
                later_l[str(r)] = {"with": lives_p.get(r), "without": max(0, int(n3.r.lives(s.me)))}
            item["later"] = later_l
            ev.append(item)
    out["evidence"] = ev
    s.set_stage(int(k))
    _ = Node
    return out


__all__ = ["classify", "dominates"]
