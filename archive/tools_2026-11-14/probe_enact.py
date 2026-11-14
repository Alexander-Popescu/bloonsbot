"""Probe (enact-fix, 2026-11-13): trace a table-core takeover run's transactions. Reading only.

Runs one takeover position (run A, ``league.takeover.play_once``, the worktree's code) with the table player's
``_enact`` / ``_due`` / ``_dropped`` / ``_note`` and every observation's action results wrapped, and prints per tick:
the decision enacted (id, how, its actions with their due ticks, busy, the queue before, ``tx_cancel``), the rows
``_due`` issued and what stays queued, rows dropped and why, the engine's answer to each of our actions (accepted /
refused and the reason, ``info``) and our cash. Then the end state (lives, cash, farms, board).

Usage: tools/probe_enact.py PID [--from T0] [--to T1] [--params JSON] [--tier fast|full] [--log PATH]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _a(a) -> str:
    n = type(a).__name__
    if n == "UpgradeTower":
        return f"Up({a.tower_id}.{a.path})"
    if n == "SellTower":
        return f"Sell({a.tower_id})"
    if n == "PlaceTower":
        return f"Place({a.tower}@{round(float(a.x))},{round(float(a.y))})"
    if n == "UseAbility":
        return f"Ability({a.tower_id}.{a.slot})"
    if n == "SendBloons":
        return f"Send({a.bloonset})"
    if n == "SetTargeting":
        return f"Tgt({a.tower_id})"
    if n == "CollectAt":
        return ""
    return n


def main(argv: list[str]) -> int:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("pid")
    ap.add_argument("--from", dest="t0", type=int, default=0)
    ap.add_argument("--to", dest="t1", type=int, default=10 ** 9)
    ap.add_argument("--params", default=None)
    ap.add_argument("--tier", default="fast")
    ap.add_argument("--log", default=None)
    ap.add_argument("--prices", action="store_true", help="first: our towers' next-tier prices at S")
    ap.add_argument("--prices-only", action="store_true", help="with --prices: stop after them")
    ap.add_argument("--read", default=None, help="only read this decision log: p1.inflight, flags, decision, reason")
    a = ap.parse_args(argv)
    if a.read:
        from bloonsim.decision_core.record import read

        for rec in read(a.read):
            t = int(rec.get("tick") or 0)
            if not a.t0 <= t <= a.t1:
                continue
            d = rec.get("decision") or {}
            p1 = d.get("p1") or {}
            print(f"t{t} ${rec.get('cash')} {d.get('how')} {d.get('id')} ${d.get('cost')} sells {d.get('sells')} | "
                  f"hold t{(rec.get('hold') or {}).get('base_tick')} passes {p1.get('hold_passes')} | inflight "
                  f"{p1.get('inflight')} | flags {d.get('flags')} | {str(d.get('reason'))[:260]}")
        return 0

    from bloonsim.decision_core import player as P
    from bloonsim.league import takeover as T
    from bloonsim.league.game import worktree_version

    lines: list[str] = []
    st = {"tick": 0}

    def say(t: int, s: str) -> None:
        if a.t0 <= t <= a.t1:
            lines.append(f"t{t} {s}")
            print(f"t{t} {s}", flush=True)

    orig_enact, orig_due, orig_dropped, orig_note, orig_act = (P.TablesPlayer._enact, P.TablesPlayer._due,
                                                               P.TablesPlayer._dropped, P.TablesPlayer._note,
                                                               P.TablesPlayer.act)

    from bloonsim.search.root import token_of

    chosen: dict[str, dict] = {}
    sold: list[tuple[int, int]] = []

    def enact(self, d, obs, snap, tick, *, busy):
        if d.kind == "answer":
            chosen[str(d.token)] = {"id": d.id, "how": d.how, "tick": int(tick), "landed": [], "refused": []}
        q = [f"{_a(x)}@{t}" for t, x in self._queue]
        out = orig_enact(self, d, obs, snap, tick, busy=busy)
        acts = [f"{_a(x)}@{tick + int(o)}" for o, x in d.actions]
        say(tick, f"ENACT {d.id} how={d.how} cost={getattr(d, 'cost', None)} acts={acts} busy={busy} "
                  f"queue_before={q} tx_cancel={self.tx_cancel} queue_after={[f'{_a(x)}@{t}' for t, x in self._queue]}")
        return out

    def due(self, obs):
        out = orig_due(self, obs)
        if out or self._queue:
            say(int(obs.tick), f"DUE issued={[_a(x) for x in out]} cash={round(float(obs.me.cash or 0))} "
                               f"inflight={[(round(c), _a(x)) for c, _s, x, _t in self._inflight]} "
                               f"queued={[f'{_a(x)}@{t}' for t, x in self._queue]}")
        return out

    def dropped(self, actions, why):
        say(st["tick"], f"DROPPED {[_a(x) for x in actions]} why={why}")
        return orig_dropped(self, actions, why)

    def note(self, msg):
        say(st["tick"], f"NOTE {msg}")
        return orig_note(self, msg)

    def act(self, obs, urgent=False):
        st["tick"] = int(obs.tick)
        me = int(getattr(obs, "player", self.index or 0))
        for r in getattr(obs, "action_results", None) or ():
            if int(getattr(r, "player", me)) != me:
                continue
            x = _a(r.action)
            if not x:
                continue
            c = chosen.get(str(token_of(r.action)))
            if c is not None:
                c["landed" if r.accepted else "refused"].append(f"{x}@t{r.tick}")
            if r.accepted and type(r.action).__name__ == "SellTower":
                sold.append((int(r.tick), int(r.action.tower_id)))
            say(int(obs.tick), f"RESULT {x} at t{r.tick} accepted={r.accepted} reason="
                               f"{getattr(r.reason, 'value', r.reason)} info={r.info} cash={round(float(obs.me.cash or 0))}")
        return orig_act(self, obs, urgent=urgent)

    P.TablesPlayer._enact, P.TablesPlayer._due, P.TablesPlayer._dropped = enact, due, dropped
    P.TablesPlayer._note, P.TablesPlayer.act = note, act

    version = worktree_version("tables", json.loads(a.params) if a.params else None)
    pos = T.by_pid()[a.pid]
    if a.prices:
        from bloonsim.analysis.eco import step_cost
        from bloonsim.data.gamedata import load_game_data
        from bloonsim.lab.answers import price_actions
        from bloonsim.match.actions import UpgradeTower

        gd = load_game_data(None, str(pos["mode"]), str(pos["ruleset"]))
        fs = T._load_state(pos, gd)
        me = int(pos["slot"])
        print(f"PRICES at S t{fs.tick} cash {round(float(fs.players[me].cash))} price_modifier "
              f"{gd.rules.price_modifier}")
        for tid, t in sorted(fs.sides[me].towers.items()):
            if getattr(t, "kind", "tower") != "tower":
                continue
            td = gd.towers[t.type_name]
            row = []
            for path in (0, 1):
                acts = (UpgradeTower(tower_id=int(tid), path=path),)
                try:
                    sc = step_cost(fs, me, acts, gd)
                except Exception as e:  # noqa: BLE001
                    sc = f"{type(e).__name__}"
                row.append(f"path{path}: list {list(td.upgrade_prices[path])} next answers "
                           f"{price_actions(fs, me, gd, acts)} eco.step_cost {sc}")
            print(f"  {tid} {t.type_name} {t.upgrade_seq.count(0)}-{t.upgrade_seq.count(1)} | " + " | ".join(row))
        if a.prices_only:
            return 0
    out = T.play_once(pos, version, a.tier, decision_log=a.log)
    bot = out.get("bot") or {}
    print("ANSWER ROWS ENACTED (tick, id, how | landed | refused):")
    seen: dict[str, int] = {}
    for c in chosen.values():
        seen[c["id"]] = seen.get(c["id"], 0) + 1
        print(f"  t{c['tick']} {c['id']} {c['how']} | landed {c['landed']} | refused {c['refused']}")
    print("ROWS ENACTED TWICE OR MORE:", {k: v for k, v in seen.items() if v > 1})
    print("TOWERS SOLD (tick, id):", sold)
    print("END", json.dumps({"tick": out.get("tick"), "over": out.get("over"), "bot": bot}, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
