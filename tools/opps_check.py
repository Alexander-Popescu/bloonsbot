"""opps_check.py [--league FILE] [--maps M ...] [--seed N] [--names A,B]: the training rules, then the bot against
every script of a league file on each map: one line per game (who died, round, lives, the script's stats).

Without ``--league`` only the rules: the arena's (``ladder_lib.search.arena``) next to the real room's (Arena,
Default): mode, ruleset, start cash, income, payout interval, lives, lottery, towers, powers banned."""
import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]


def rules_line(gd) -> str:
    r = gd.rules
    return (f"{r.mode}/{r.ruleset}: cash {r.initial_cash:g} income {r.initial_income:g} every {r.give_cash_timer:g} s, "
            f"lives {r.start_lives}, towers {r.selectable_tower_count} + lottery {r.can_roll_lottery}, "
            f"max powers {r.maximum_powers}, banned {list(r.banned_powers)}, forced {list(r.forced_powers)}, "
            f"files {list(r.files)}")


def legal(gd, mode, ruleset, players) -> int:
    """Per script: the plan map sides where a place item has no legal spot on an empty board for any of its towers
    (``"lottery"``: each tower of the spec's list), and the towers with no spot there."""
    from bloonsim.league import game as G
    from bloonsim.league.script import place_action
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import new_state
    from net_lib.data import plan_maps

    lo = Loadout(tuple(G.BOT_TOWERS), G.bot_powers_for(gd))
    for p in players:
        items = [it["place"] if isinstance(it["place"], list) else [it["place"]] for it in p["build"] if "place" in it]
        bad, none = [], set()
        for m in plan_maps(gd):
            for side in ("left", "right"):
                st = new_state(MatchConfig(map_name=m, loadouts=(lo, lo), seed=1, mode=mode, ruleset=ruleset,
                                           map_sides=(side, "right" if side == "left" else "left")), gd)
                ok = {t: place_action(st, gd, 0, t) is not None
                      for t in {t for ts in items for t in ts if t != "lottery"} | set(p.get("lottery", ()))}
                none |= {f"{t}@{m}/{side}" for t, v in ok.items() if not v}
                if any(not any(ok[x] for t in ts for x in (p.get("lottery", ()) if t == "lottery" else [t])) for ts in items):
                    bad.append(f"{m}/{side}")
        print(f"{p['name']}: place items without a spot on {len(bad)} sides {bad}; towers without a spot: "
              f"{sorted(none)}", flush=True)
    return 0


def main() -> int:
    from bloonsim.data.gamedata import load_game_data
    from bloonsim.league import game as G
    from ladder_lib.search import arena

    ap = argparse.ArgumentParser()
    ap.add_argument("--league")
    ap.add_argument("--maps", nargs="+", default=["snowy_castle"])
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--names", default="")
    ap.add_argument("--legal", action="store_true", help="no game: each place item's spot on every plan map side")
    o = ap.parse_args()
    gd, mode, ruleset = arena()
    print("training:", rules_line(gd), "| bot powers", list(G.bot_powers_for(gd)))
    print("real room:", rules_line(load_game_data(None, "Arena", "Default")))
    if not o.league:
        from bloonsim.match.sends import unlock_round

        r = gd.rules
        print(f"camo from round {r.camo_unlock_round} (x{r.camo_cost_mod:g}), regrow from {r.regen_unlock_round} "
              f"(x{r.regen_cost_mod:g}); towers " + ", ".join(f"{t} ${gd.towers[t].base_cost:g}"
                                                               for t in gd.player_towers))
        print("camo targeting:", ", ".join(
            f"{t} " + ("base" if gd.towers[t].can_target_camo else "/".join(
                f"p{p}t{k}" for p in (0, 1) for k in range(1, 5)
                if "CanTargetCamo" in json.dumps((gd.upgrades.get((t, p, k)) or SimpleNamespace(raw={})).raw)))
            for t in gd.player_towers))
        for s in sorted(gd.sends, key=lambda s: (unlock_round(gd, s), s.cost)):
            print(f"  {s.name}: ${s.cost:g}, {s.quantity} x {s.interval:g}, from round {unlock_round(gd, s)}")
        return 0
    from league_lib.arena import BOT, play

    if not o.legal and G.hash_seed_problem() is not None:  # games need fixed string hashes: run again in a game process
        import subprocess

        from bloonsim.league import version as V

        return subprocess.run(V.game_cmd(ROOT, "tools/opps_check.py", *sys.argv[1:]), env=V.game_env(),
                              check=False).returncode
    names = [x for x in o.names.split(",") if x]
    players = [p for p in json.loads(Path(o.league).read_text(encoding="utf-8"))["players"]
               if p.get("kind") == "script" and (not names or p["name"] in names)]
    if o.legal:
        return legal(gd, mode, ruleset, players)
    for p in players:
        for m in o.maps:
            r = play(dict(BOT), p, m, o.seed, int(p.get("max_round") or 30))
            s = (r.get("stats") or [None, None])[1] or {}
            dead = {0: "script died", 1: "bot died"}.get(r["winner"], "none") if r["why"] == "death" else r["why"]
            print(json.dumps({"opp": p["name"], "map": m, "winner": ["bot", "script", None][r["winner"] if r[
                "winner"] is not None else 2], "end": dead, "round": r.get("round"), "lives": r.get("lives"),
                "build": f"{s.get('build_done')}/{s.get('build_planned')} skipped {s.get('skipped')}",
                "sends": f"{s.get('sends_sent')}/{s.get('sends_scheduled')} left {s.get('stream_left')}",
                "defend_answers": s.get("answers"), "lottery": r.get("lottery", [None, None])[1],
                "notes": [n for n in s.get("notes", []) if "all-in" in n or "skip" in n or "Power" in n],
                "errors": r.get("errors"), "s": r.get("seconds")}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
