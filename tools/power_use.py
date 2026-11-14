"""Count who has (loadout) or uses (ActivatePower) a power outside the bot's three, over the pool and the ladder."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bloonsim.league import paths  # noqa: E402
from bloonsim.league import pool as P  # noqa: E402
from bloonsim.players.pro import load_records  # noqa: E402
from ladder_lib.game import survival_fids  # noqa: E402

THREE = {"TowerPower_Boost", "BloonPower_Boost", "TrackPower_RedHotSpikes"}


def other(rec: dict, slot: int) -> tuple[list[str], list[str]]:
    """(loadout powers outside the three, used powers outside the three) of one slot."""
    pl = next((p for p in rec.get("players") or [] if int(p.get("slot", -1)) == slot), {})
    have = sorted((set(pl.get("powers") or []) | set(pl.get("powers_sim") or [])) - THREE)
    used = sorted({str(a.get("power")) for a in rec.get("actions") or []
                   if a.get("type") == "ActivatePower" and int(a.get("p", -1)) == slot} - THREE)
    return have, used


def fmt(h: list[str], u: list[str]) -> str:
    return f"loadout {h or '-'} used {u or '-'}"


def main() -> int:
    pool = P.load_pool()
    ds = (pool.get("dataset") or {}).get("path")
    rec_of = lambda mid: load_records(str(paths.records_dataset(ds, mid)))[mid]  # noqa: E731
    league_mids = {str(s["match_id"]) for s in pool["seats"]}
    mids = sorted({str(s["match_id"]) for s in P.ladder_seats(pool)})
    m_count: Counter = Counter()
    hit = 0
    print(f"== pool: {len(mids)} distinct matches (league seats {len(league_mids)}, + P-only seats)")
    for mid in mids:
        rec = rec_of(mid)
        found = set()
        for slot in (0, 1):
            h, u = other(rec, slot)
            if h or u:
                print(f"{mid} slot {slot}{'' if mid in league_mids else ' (P-only)'}: {fmt(h, u)}")
                found |= set(h) | set(u)
        hit += bool(found)
        m_count.update(found)
    print(f"pool matches with another power (loadout or used): {hit} / {len(mids)}")
    three: Counter = Counter()
    for mid in mids:
        rec = rec_of(mid)
        for pl in rec.get("players") or []:
            three.update(f"loadout {x}" for x in set(pl.get("powers") or []) & THREE)
        three.update(f"used {a.get('power')}" for a in rec.get("actions") or []
                     if a.get("type") == "ActivatePower" and a.get("power") in THREE)
    print(f"the three in pool records (slot-loadouts holding / activation count): {dict(three) or 'none'}")
    fids = survival_fids()
    print(f"\n== ladder: {len(fids)} seats. Fixture M/S~s: the recorded opponent plays slot S; the bot takes slot 1-S"
          " (league.game.match_config), so the pro the bot is compared with is slot 1-S")
    s_count, o_count = Counter(), Counter()
    n_s = n_o = 0
    for fid in fids:
        mid, slot = fid.split("~")[0].split("/")
        slot = int(slot)
        rec = rec_of(mid)
        hs, us = other(rec, slot)
        ho, uo = other(rec, 1 - slot)
        n_s += bool(hs or us)
        n_o += bool(ho or uo)
        s_count.update(set(hs) | set(us))
        o_count.update(set(ho) | set(uo))
        if hs or us or ho or uo:
            print(f"{fid}: slot {slot} (recorded opp) {fmt(hs, us)} | slot {1 - slot} (bot's seat) {fmt(ho, uo)}")
    print(f"seats whose slot-S player (the fid's slot) has/uses another power: {n_s} / {len(fids)}")
    print(f"seats whose slot-(1-S) player (the other slot) has/uses another power: {n_o} / {len(fids)}")
    print("\n== power -> matches in pool | ladder seats (fid slot S) | ladder seats (other slot 1-S)")
    for pw in sorted(set(m_count) | set(s_count) | set(o_count)):
        print(f"{pw:40s} {m_count[pw]:4d} {s_count[pw]:4d} {o_count[pw]:4d}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
