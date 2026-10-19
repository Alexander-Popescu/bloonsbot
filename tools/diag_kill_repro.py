"""Reproduce one kill-finder verdict of the bot against the true state (diagnosis tooling).

Replays game ``--index`` of the evaluation (``tools/diagnose_game.py``'s loop: same seed, map, side, jitter) up to
the bot's decision at ``--tick`` (a kill think tick from its timeline), and there forks plan ``--key`` (a rush
lattice key) with the kill finder's own fork (``killfinder.KillFinder.run``) on (A) the bot's belief state (what
its think judged) and (B) the true match state (privileged), with and without the defender's reactions, and prints
the verdicts, the lives taken and the differences between the two states that the fork reads. The match continues
to the end and the opponent's real lives lost after the order are printed too.

Usage (from the worktree root, through tools/venv_run.py):
  tools/diag_kill_repro.py --index 3 --tick 19075 --key "1xZebraSpaced1+1xMOABSpaced1|allout|boost:first"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)


def fork_both(d: Any, obs: Any, key: str, attacker: int) -> dict[str, Any]:
    """The kill finder's fork of ``key`` (sent by ``attacker``) on the attacker's belief and on the true state."""
    from bloonsim.decision.belief import build_belief
    from bloonsim.decision.killfinder import KillFinder
    from bloonsim.decision.rushes import lattice_for_state
    from bloonsim.match.snapshot import clone_state

    inner = d.slots[attacker].player.inner
    cfg = inner.scfg
    gd = d.gd
    me = attacker
    true_ms = d.r.state
    belief = build_belief(true_ms, gd, me, inner.model, cfg)
    cash = float(obs.me.cash or 0.0) - sum(p.cost for p in inner._pending)
    plan = None
    for c in (cash, cash + 2000.0, cash + 10000.0):
        lat = lattice_for_state(belief, me, gd, cash=c, income=float(obs.me.income or 0.0),
                                spacing_options=cfg.kill_finder_spacings, horizon_s=cfg.kill_horizon_s,
                                max_pairs=cfg.kill_finder_pairs)
        cands = [p for p in lat.plans(4096) if p.key == key]
        if not cands:  # a refinement of a lattice plan (KillBudget.refine_forks: smaller counts of its family)
            for p0 in lat.plans(4096):
                cands = [q for q in lat.siblings(p0) if q.key == key]
                if cands:
                    break
        if cands:
            plan = cands[0]
            break
    out: dict[str, Any] = {"tick": int(obs.tick), "cash": round(cash, 1), "key": key, "found": plan is not None}
    if plan is None:
        return out
    out["plan"] = {"purchase_ticks": list(plan.purchase_ticks), "boost_tick": plan.boost_tick,
                   "first_spawn": plan.first_spawn_tick, "cost": plan.cost}
    reactions = tuple(r.strip() for r in cfg.kill_finder_reactions.split(",") if r.strip())
    o = 1 - me
    for name, ms in (("belief", belief), ("true", clone_state(true_ms, drop_events=True))):
        kf = KillFinder(ms, o, gd, sim_s=cfg.kill_sim_s, lives_margin=cfg.kill_finder_margin, reactions=reactions)
        try:
            res = {}
            for lab, rs in (("no_reactions", ()), ("reactions", kf.reactions)):
                f = kf.run(plan, rs)
                res[lab] = {"verdict": f.verdict, "lives_before": f.lives_before, "taken": f.lives_taken,
                            "leak": f.leak_tick, "death": f.death_tick, "end": f.end_tick, "bought": f.bought,
                            "rejected": list(f.rejected), "note": f.note}
            res["reactions_available"] = list(kf.reactions)
            out[name] = res
        finally:
            kf.close()
    # what differs between the two states for the defender (fields the fork reads)
    bp, tp = belief.players[o], true_ms.players[o]
    bs, ts = belief.sides[o], true_ms.sides[o]
    out["defender_diff"] = {
        "cash": [round(float(bp.cash), 1), round(float(tp.cash), 1)],
        "lives": [int(bp.lives), int(tp.lives)],
        "towers": [len(bs.towers), len(ts.towers)],
        "tower_set_equal": sorted((t.type_name, t.p1, t.p2) for t in bs.towers.values()) ==
        sorted((t.type_name, t.p1, t.p2) for t in ts.towers.values()),
        "powers": [[(t.power, t.uses, round(float(t.elapsed), 1)) for t in bp.powers],
                   [(t.power, t.uses, round(float(t.elapsed), 1)) for t in tp.powers]],
        "queue_on_defender": [len(bs.spawner.send_queue), len(ts.spawner.send_queue)],
        "pending_actions": [len(belief.pending_actions), len(true_ms.pending_actions)],
        "network": [len(belief.network), len(true_ms.network)],
    }
    # the plan's sends at its ticks on the true state, the defender (a) passive, (b) with its power activations of
    # the match, (c) with every action it took in the match (pass-1 log: builds and upgrades the fork's defender
    # model does not make)
    log = getattr(d, "pass1_log", None)
    if log is not None:
        from bloonsim.analysis._core import BLOON_BOOST
        from bloonsim.match.actions import ActivatePower, SendBloons

        sends = [(t, me, SendBloons(so.bloonset, camo=so.camo, regrow=so.regrow))
                 for so, t in zip(plan.sends, plan.purchase_ticks)]
        if plan.boost_tick is not None:
            sends.append((plan.boost_tick, me, ActivatePower(BLOON_BOOST)))
        end = max(plan.purchase_ticks) + 90 * 60
        dl = [(at, p, x) for (dec, at, p, x) in log if p == o and dec >= int(obs.tick) and at <= end]
        variants = {"passive": sends, "def_powers": sends + [v for v in dl if isinstance(v[2], ActivatePower)],
                    "def_all": sends + dl,
                    "def_all_before_first_spawn": sends + [v for v in dl if v[0] <= plan.first_spawn_tick]}
        dec_out = {}
        for name, acts in variants.items():
            rr = d.r.clone()
            l0 = rr.lives(o)
            for at, p, x in sorted(acts, key=lambda v: v[0]):
                rr.submit(p, x, at_tick=max(at, rr.tick))
            while not rr.over and rr.tick < end:
                rr.step(min(600, end - rr.tick))
            dec_out[name] = {"lost": int(l0 - rr.lives(o)), "dead": bool(rr.game_over(o))}
        out["true_decomposition"] = dec_out
        out["defender_actions_first_10s"] = [(at, repr(x)[:80]) for (at, p, x) in dl if at <= int(obs.tick) + 600][:20]
    ap, atp = belief.players[me], true_ms.players[me]
    out["attacker_diff"] = {"cash": [round(float(ap.cash), 1), round(float(atp.cash), 1)],
                            "queue_on_attacker": [len(belief.sides[me].spawner.send_queue),
                                                  len(true_ms.sides[me].spawner.send_queue)]}
    return out


def main(argv: list[str] | None = None) -> int:
    import diagnose_game as dg

    ap = argparse.ArgumentParser()
    ap.add_argument("--index", type=int, required=True)
    ap.add_argument("--tick", type=int, required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--attacker", default="bot", choices=("bot", "br"))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--bot", default="search")
    ap.add_argument("--opponent", default="br")
    ap.add_argument("--variant", default=None)
    ap.add_argument("--maps", default="park,the_rift,offside,shipwreck,hydro_dam")
    ap.add_argument("--max-minutes", type=float, default=40.0)
    ap.add_argument("--json", default=None)
    a = ap.parse_args(argv)
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    a.from_round, a.sample_s, a.oracle_plans, a.oracle_forks, a.replay_window_s = 99, 1e9, 0, 0, 40.0
    job, meta, _ = dg.make_job(a, gd)
    d1 = dg.Diag(a, gd, job, meta)
    d1.play()  # pass 1: the action log of both players
    d = dg.Diag(a, gd, job, meta)
    d.pass1_log = d1.actions_log
    att = meta.bot_side if a.attacker == "bot" else 1 - meta.bot_side
    found: dict[str, Any] = {}

    def hook(dd: Any, i: int, t: int, obs: Any) -> None:
        if i == att and t == a.tick and not found:
            found.update(fork_both(dd, obs, a.key, att))

    d.hook = hook
    res = d.play()
    leaks = list(getattr(d.slots[1 - att].player, "_leaks", []))
    found["defender_leaks_after"] = [x for x in leaks if a.tick <= x[0] <= a.tick + 90 * 60]
    from bloonsim.match.actions import ActivatePower, SendBloons

    found["attacker_sends_after"] = [(dec, at, repr(x)[:70]) for (dec, at, p, x) in d.actions_log
                                     if p == att and a.tick - 600 <= dec <= a.tick + 900
                                     and isinstance(x, (SendBloons, ActivatePower))]
    found["attacker_orders_near"] = [o for o in d.slots[att].player.inner.orders
                                     if a.tick - 600 <= int(o.split()[0][1:]) <= a.tick + 900]
    found["result"] = res
    txt = json.dumps(found, indent=1, default=str)
    print(txt)
    if a.json:
        Path(a.json).write_text(txt + "\n", encoding="utf-8")
    return 0 if found.get("found") else 1


if __name__ == "__main__":
    sys.exit(main())
