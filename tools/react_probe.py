"""One think of ``react.defend`` on a saved ladder state: our lives and cash set, a stream of his sends at us issued
and stepped for a while first; prints the position, every row and the answer taken.

    python3 -I "<main>/tools/venv_run.py" "<worktree>" tools/react_probe.py <state.bin> <our slot>
        [--lives 60] [--cash 100] [--sends 10] [--what RedGroup1] [--ticks 120]
    python3 -I ... tools/react_probe.py <live trace.btrace> 0 --kill T[,T...] [--take SET:N[:camo][:regrow][:farms][:boost]]
        [--only landed|on]

``--kill``: a kill's start and its re-check, side by side, at the live player's first think at or after each tick
T of the trace (the state imported as live: ``loop.run_trace`` from T - 120, the think's own state, saved next to
the trace's ``live_sim`` replay as ``kill_<T>.bin``, reused when there). On it: ``react.kill`` (no wait, called
again with its ``seen`` until it forks nothing new) with its rows, or with ``--take`` the kill a decision-log row
names (N sends of SET, with ``farms`` every farm sold); ``react.kill_holds`` and the stream's damage from now
(the fork with no answer of his and with his all-in from now) on that state; the player's ``_send`` (the first
sends and sales); then the same at the next think (``_think``'s ``_think_at``) twice:
(landed) the first actions landed at their delay, nothing of ours pending; (on their way) none landed yet, each
pending with its landing ``SEND_PACE`` ticks after the one before from the re-check on (the live enactor's pace).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

#: ticks between two of our sends landing live (``act.jsonl``: the send cell switch, about 1 s)
SEND_PACE = 60


def _captured(trace: str, at: int, gd: object) -> tuple[object, dict]:
    """(the state of the live player's first think at or after tick ``at`` of ``trace``, its facts)."""
    import json

    from bloonsim.decision_core.player import PlanPlayer
    from bloonsim.fork.pool import dumps, loads
    from bloonsim.league.paths import main_checkout
    from bloonsim.live.loop import run_trace
    from bloonsim.match.snapshot import clone_state

    d = main_checkout() / "game_data" / "league" / "live_sim" / Path(trace).stem
    b, j = d / f"kill_{at}.bin", d / f"kill_{at}.json"
    if not b.is_file():
        d.mkdir(parents=True, exist_ok=True)
        think, got = PlanPlayer._think, {}

        def hook(self, st, me, tick):  # noqa: ANN001
            if not got and int(tick) >= at:
                got.update(blob=dumps(clone_state(st), gd), me=int(me), tick=int(tick),
                           offset=int(self.his_extra_lives), opening=list(self.opening or ()) or None)
            return think(self, st, me, tick)

        PlanPlayer._think = hook
        try:
            run_trace(trace, workers=0, fast=True, skip_ticks=max(0, at - 120), max_ticks=600)
        finally:
            PlanPlayer._think = think
        if not got:
            raise SystemExit(f"no think at or after t{at} in {trace}")
        b.write_bytes(got.pop("blob"))
        j.write_text(json.dumps(got))
    return loads(b.read_bytes(), gd), json.loads(j.read_text())


def kill_probe(trace: str, ticks: list[int], take: dict | None = None, only: str | None = None) -> None:
    """``--kill`` (module docstring)."""
    from types import SimpleNamespace

    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.decision_core.player import PlanPlayer
    from bloonsim.fast.rollout import Rollout
    from bloonsim.match.actions import SendBloons
    from bloonsim.match.snapshot import clone_state

    gd, pr = load_game_data(), P.DEFAULT
    for at in ticks:
        st, f = _captured(trace, at, gd)
        me, off, tick = f["me"], f["offset"], f["tick"]
        his_towers = tuple(st.config.loadouts[1 - me].towers)
        his0 = R._his(st, me, off)
        print(f"== t{tick} r{int(st.round.current or 0)}: our lives {st.players[me].lives} cash "
              f"{float(st.players[me].cash):,.0f}; his lives {his0} cash {float(st.players[1 - me].cash):,.0f}, his "
              f"queue {len(st.sides[1 - me].spawner.send_queue)}, his towers {len(st.sides[1 - me].towers)}", flush=True)
        if take:  # the live kill's sends and sales, as its decision-log row names them
            from bloonsim.match.actions import ActivatePower

            b = R.bloon_boost(st, gd, me) if take.get("boost") else None  # Bloon Boost before the sends
            k = ((R._sold(R._farm_sales(st, me, gd)) if take.get("farms") else ()),
                 [ActivatePower(b)] * (b is not None) +
                 [SendBloons(take["set"], camo=take["camo"], regrow=take["regrow"]) for _i in range(take["n"])], 0)
        else:
            seen: dict = {}
            for _n in range(8):  # as live, each call forks the candidates the calls before did not (``seen``)
                rows: list = []
                k = R.kill(st, me, gd, his_towers, rows, seen, off, False, None,
                           tuple(f["opening"]) if f["opening"] else None, pr)
                for r in rows:
                    print("  start: " + R.row_words(r)[:400])
                if k is not None or not rows:
                    break
        if k is None or not k[1]:
            print("  start: no kill")
            continue
        def timed(fn, *a):  # noqa: ANN001, ANN202 - (its result, "s, forks")
            t0, f0 = time.perf_counter(), R.FORKS[0]
            out = fn(*a)
            return out, f"{time.perf_counter() - t0:.2f} s, {R.FORKS[0] - f0} forks"

        def damage(s, stream, sales, pend):  # noqa: ANN001, ANN202 - his lives lost: no answer, each answer model
            keep, out = R.ANSWER_MODEL, {}
            for model in ("none", "instant", "paced", "human"):
                R.ANSWER_MODEL = keep if model == "none" else model
                ans = None if model == "none" else R._answer(1 - me, gd, his_towers, R.DELAY_TICKS, pr)[0]
                out[model] = R.run(s, me, gd, ours=sales, stream=stream, by=me, ticks=pr.RUSH_TICKS, foe=True,
                                   issued=pend, answer=ans, pr=pr)[1]
            R.ANSWER_MODEL = keep
            return out

        sales, stream = list(k[0]), list(k[1])
        holds0, h0 = timed(R.kill_holds, st, me, gd, his_towers, sales, stream, off, pr)
        print(f"  start: {len(stream)} actions, {len(sales)} sales; kill_holds {holds0} ({h0}); the stream from now: "
              f"he loses {damage(st, stream, sales, ())} of {his0} (need {his0 * pr.KILL_MARGIN:.0f})")
        me_ = SimpleNamespace(_stream=list(stream), _sales=list(sales), gd=gd, _kill_sent=set())
        acts = PlanPlayer._send(me_, st, me)
        t1 = tick + max(map(R.delay, acts)) + 6
        print(f"  sent at t{tick}: {[repr(a)[:60] for a in acts]}; left {len(me_._stream)} actions, "
              f"{len(me_._sales)} sales; re-check at t{t1}")
        for how in [h for h in ("landed", "on their way") if not only or h.startswith(only)]:
            ms = clone_state(st)
            ro = Rollout(ms, gd, copy=False, require_native=False)
            n0 = len(ms.action_results)
            if how == "landed":
                for a in acts:
                    ro.submit(me, a, tick + R.delay(a))
            ro.step(t1 - tick)
            s1 = ro.state
            refused = [(type(x.action).__name__, str(getattr(x.reason, "value", x.reason)))
                       for x in s1.action_results[n0:] if int(x.player) == me and not x.accepted]
            pend = [] if how == "landed" else [(a, t1 + SEND_PACE * i) for i, a in enumerate(acts)]
            holds1, h1 = timed(R.kill_holds, s1, me, gd, his_towers, me_._sales, me_._stream, off, pr)
            print(f"  re-check ({how}) t{int(s1.tick)}: cash {float(s1.players[me].cash):,.0f}, his lives "
                  f"{R._his(s1, me, off)}, his queue {len(s1.sides[1 - me].spawner.send_queue)}, our refused "
                  f"{refused}; the stream left: he loses "
                  f"{damage(s1, me_._stream, me_._sales, pend)}; kill_holds {holds1} ({h1})", flush=True)


def main(argv: list[str] | None = None) -> int:
    if "--kill" in (argv if argv is not None else sys.argv[1:]):
        args = list(argv if argv is not None else sys.argv[1:])
        i = args.index("--kill")
        take = None
        if "--take" in args:  # SET:N[:camo][:regrow][:farms][:boost]
            w = args[args.index("--take") + 1].split(":")
            take = {"set": w[0], "n": int(w[1]), "camo": "camo" in w, "regrow": "regrow" in w, "farms": "farms" in w,
                    "boost": "boost" in w}
        kill_probe(args[0], [int(x) for x in args[i + 1].split(",")], take,
                   args[args.index("--only") + 1] if "--only" in args else None)
        return 0
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.decision_core import plan as P
    from bloonsim.decision_core import react as R
    from bloonsim.fast.rollout import Rollout
    from bloonsim.fork.pool import loads
    from bloonsim.league.game import BOT_TOWERS
    from bloonsim.match.actions import SendBloons

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("state")
    ap.add_argument("me", type=int)
    ap.add_argument("--lives", type=int, default=None, help="our lives (default: as in the state)")
    ap.add_argument("--cash", type=float, default=None, help="our cash (default: as in the state)")
    ap.add_argument("--trace", action="store_true", help="per plan-step answer: our results in its fork, towers at its end")
    ap.add_argument("--sends", type=int, default=10)
    ap.add_argument("--what", default="RedGroup1")
    ap.add_argument("--ticks", type=int, default=120)
    a = ap.parse_args(argv)
    gd = load_game_data()
    me, him = a.me, 1 - a.me
    ms = loads(Path(a.state).read_bytes(), gd)
    ms.players[him].cash = float(ms.players[him].cash) + 100_000.0
    r, n0 = Rollout(ms, gd, copy=False, require_native=False), len(ms.action_results)
    for i in range(a.sends):  # one every 20 ticks: the queue takes them
        r.submit(him, SendBloons(a.what), int(r.tick) + 20 * i)
    r.step(a.ticks)
    st = r.state
    print("his sends refused:", sum(not x.accepted for x in st.action_results[n0:] if int(x.player) == him))
    if a.lives is not None:
        st.players[me].lives = a.lives
    if a.cash is not None:
        st.players[me].cash = a.cash
    sd = st.sides[me]
    steps = P.load(str(sd.map_name), str(sd.map_side))
    towers = lambda s: [f"{t.type_name} {tuple(t.upgrade_seq).count(0)}/{tuple(t.upgrade_seq).count(1)} at "  # noqa: E731
                        f"{float(t.x):.0f},{float(t.y):.0f}" for t in s.sides[me].towers.values()
                        if getattr(t, "kind", "tower") == "tower"]
    print(f"t{int(r.tick)} r{int(st.round.current or 0)} {sd.map_name} {sd.map_side}: lives {st.players[me].lives}, "
          f"cash {float(st.players[me].cash):.0f}, towers {towers(st)}, bloons on our track {int(sd.bloons.alive.sum())}")
    if a.trace:
        n1 = len(st.action_results)
        for x in [None] + [x for x in R.answers(st, me, gd, BOT_TOWERS, steps, set()) if x.group == 0]:
            acts = () if x is None else x.actions
            lost, _h, n, f, _at, _th = R.run(st, me, gd, ours=acts, steps=steps, sold=set())
            res = [(int(y.tick), type(y.action).__name__, str(getattr(y.reason, "value", y.reason)))
                   for y in f.state.action_results[n1:] if int(y.player) == me]
            print(f"  fork {'base' if x is None else x.label} {[repr(y) for y in acts]}: lost {lost} in {n} ticks; "
                  f"our results {res}; towers at its end {towers(f.state)}")
    rows: list = []
    ans = R.defend(st, me, gd, [t for t in BOT_TOWERS], steps, set(), rows)
    for x in rows:
        print("  " + R.row_words(x))
    print("taken:", None if ans is None else (ans.label, [repr(x) for x in ans.actions]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
