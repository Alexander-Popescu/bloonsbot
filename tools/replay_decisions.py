"""Replay a decision log through ``SearchPlayer.act`` and diff the records (branch ``act-log``;
``bloonsim/decision/declog.py``, docs/decision/DESIGN.md "Decision and fork logs").

    python tools/replay_decisions.py LOG [--workers N] [--out FILE]      re-play LOG's position, diff every record
    python tools/replay_decisions.py --record POSITION --out FILE [--workers N] [--volatile] [--behaviour B]
    python tools/replay_decisions.py --compare A B                        diff two logs field by field
    python tools/replay_decisions.py --compare-behaviours A B --positions b3:base,spend:fixhold [--workers N]
                                     [--out FILE] [--max-diff N]
        play every position with behaviour A and with behaviour B (decision/behaviours/<name>.json; no match) and
        report, per position, the candidate diffs (the arbiter's candidate list per decision: kind, key, rank, open),
        the choice diffs (emitted actions, holds, eco held), the status / think / order diffs and the fork-order
        and verdict diffs per query (branch ``act-eval``). The verdicts of the plans both behaviours judged before
        the plays diverge (the first decision whose emitted actions or holds differ, ``diverged_at``) must not
        move: a behaviour reorders and reprices, it does not change a verdict; after the divergence the two plays
        are on different boards and their verdict diffs are listed apart (``verdicts_after_divergence``); a plan
        pruned by one order and forked by the other is an order effect, not a verdict diff

Positions (the header's ``position`` record says which one a log came from):

* ``b3:<base|rhs|farms>[:<preset>][:<seconds>]``: a B3 board of ``tests/decision/test_vulnfinder.py`` (meta vs meta
  on Park snapshotted at round 10) with the bench rush of ``tools/bench_verdicts.py`` (a ``PlanSender`` attacker,
  player 0) against the ``SearchPlayer`` (``preset``, default ``default``) defending as player 1, bound to the match,
  for ``seconds`` (default 8) after the rush's first spawn: kill thinks, kill curve, threat thinks, event re-checks
  and the spend decision run as in a match;
* ``spend:<fixhold|dropped>``: the planted boards of ``tests/decision/test_spend.py`` (Park, round 18, a planted
  vulnerability report whose fix is one Bloonchipper), played through ``act`` at the planted ticks: the fix money
  held to ``needed_by - fix_lead_ticks`` then bought (``fixhold``), or dropped by a later safe report (``dropped``).

Fixtures: ``tests/decision/fixtures/decisions_*.jsonl`` are ``--record`` outputs (volatile fields nulled, per-record
versions dropped); ``tests/decision/test_declog.py`` replays them on 0 and 8 fork workers and in a second process.
Exit code 1 when records differ. Never a match evaluation (docs/AGENT_RULES.md).
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS = ROOT / "tests" / "decision"
FIXTURES = TESTS / "fixtures"

PERIOD = 6
#: the B3 boards' bench rush (tools/bench_verdicts.py): plan key, attacker cash
B3 = {"base": ("16xPinkGroup1|allout|boost:first", 1500.0), "rhs": ("6xWhiteSpaced1+r|allout", 1100.0),
      "farms": ("18xBlackSpaced1|allout|boost:first", 1100.0)}
SPEND = {"fixhold": {"round": 18, "cash_extra": 50.0, "buy_in": 212},
         "dropped": {"round": 18, "cash": 2000.0, "buy_in": 600, "safe_after": 270}}


# ------------------------------------------------------------------------------------------------------------------
# positions
# ------------------------------------------------------------------------------------------------------------------

def position_spec(name: str, behaviour: str | None = None) -> Any:
    """A position name -> :class:`bloonsim.decision.declog.PositionRecord`. ``behaviour``: the behaviour file the
    player decides with (``params["behaviour"]``; None = the preset's, i.e. the fixtures' default)."""
    from bloonsim.decision.declog import PositionRecord

    parts = name.split(":")
    kind = parts[0]
    extra = {"behaviour": behaviour} if behaviour else {}
    if kind == "b3":
        board = parts[1] if len(parts) > 1 else "base"
        if board not in B3:
            raise SystemExit(f"b3 board {board!r} (one of {sorted(B3)})")
        preset_name = parts[2] if len(parts) > 2 and parts[2] else "default"
        seconds = float(parts[3]) if len(parts) > 3 else 8.0
        key, cash = B3[board]
        return PositionRecord(kind="b3", map="park", side=1,
                              params={"board": board, "preset": preset_name, "seconds": seconds, **extra},
                              config={"map_name": "park", "seed": 1, "core": "cpp_full", "round": 10,
                                      "attacker": {"plan": key, "cash": cash, "delay_s": 4}},
                              source={"builder": "tests/decision/test_vulnfinder.py:board"})
    if kind == "spend":
        case = parts[1] if len(parts) > 1 else "fixhold"
        if case not in SPEND:
            raise SystemExit(f"spend case {case!r} (one of {sorted(SPEND)})")
        preset_name = parts[2] if len(parts) > 2 and parts[2] else "default"
        return PositionRecord(kind="spend", map="park", side=0, params={"case": case, "preset": preset_name, **extra},
                              config={"map_name": "park", "seed": 1, "round": SPEND[case]["round"],
                                      **{k: v for k, v in SPEND[case].items() if k != "round"}},
                              source={"builder": "tests/decision/test_spend.py:_setup"})
    raise SystemExit(f"unknown position kind {kind!r} (b3 | spend)")


def _executor(gd: Any, workers: int) -> Any:
    if not workers:
        return None
    from bloonsim.decision.forkpool import shared_pool

    return shared_pool(int(workers), gd)


def _b3_plan(gd: Any, ms: Any, key: str, cash: float, delay_s: int = 4) -> Any:
    from bloonsim.decision.rushes import lattice_for_state

    want = key.replace("|allout", f"|delay:{delay_s}")
    plans = lattice_for_state(ms, 0, gd, cash=cash, max_variants=6, max_pairs=2,
                              spacing_options=f"allout,delay:{delay_s}").plans(64)
    hit = [p for p in plans if p.key == want] or [p for p in plans if p.key == key]
    if not hit:
        raise SystemExit(f"plan {want} not in the lattice: {[p.key for p in plans][:20]}")
    return hit[0]


def _player(gd: Any, pos: Any, sink: Any, workers: int, sample_every: int) -> Any:
    from bloonsim.decision.config import preset
    from bloonsim.decision.player import SearchPlayer

    scfg = preset(pos.params.get("preset", "default"))
    beh = pos.params.get("behaviour")
    if beh:  # an explicit behaviour: the config names it (the player resolves it with the preset's aliases)
        scfg = replace(scfg, behaviour=str(beh))
    p = SearchPlayer(scfg, gd=gd, fork_executor=_executor(gd, workers), log_sink=sink)
    if beh:
        pos.behaviour_hash = p.behaviour.hash
    p.log_match_id = pos.name
    p.log_seed = int(pos.config.get("seed", 1))
    p.log_position = pos
    p.log_sample_every = int(sample_every)
    return p


def _play_b3(gd: Any, pos: Any, sink: Any, workers: int, sample_every: int) -> Any:
    from bloonsim.decision.vulnfinder import PlanSender
    from bloonsim.match.match import Match
    from bloonsim.match.runner import PlayerSlot, drive, start_players
    from bloonsim.match.snapshot import clone_state

    if str(TESTS) not in sys.path:
        sys.path.insert(0, str(TESTS))
    import test_vulnfinder as tv  # the B3 boards

    ms = tv.board(gd, pos.params["board"])
    att = pos.config["attacker"]
    plan = _b3_plan(gd, ms, att["plan"], float(att["cash"]), int(att.get("delay_s", 4)))
    m = Match.from_state(clone_state(ms), gd)
    p = _player(gd, pos, sink, workers, sample_every)
    p.bind_match(m, 1)
    slots = (PlayerSlot(player=PlanSender(plan), decision_period_ticks=1),
             PlayerSlot(player=p, decision_period_ticks=PERIOD))
    start_players(m, slots)
    end = plan.first_spawn_tick + int(float(pos.params.get("seconds", 8.0)) * 60)
    while m.result is None and m.state.tick < end:
        drive(m, slots, 60)
    return p


def _spend_setup(gd: Any, pos: Any, sink: Any, workers: int, sample_every: int, rnd: int, cash: float) -> tuple:
    from bloonsim.match.config import Loadout, MatchConfig
    from bloonsim.match.match import match_info
    from bloonsim.match.observation import build_observation
    from bloonsim.match.scenario import PlayerSpec, Scenario, build_state

    meta = ("Bloonchipper", "BananaFarm", "MonkeyApprentice")
    cfg = MatchConfig(map_name="park", loadouts=(Loadout(meta), Loadout(meta)), seed=1)
    sc = Scenario(config=cfg, round=rnd, time_into_round=0.0,
                  players=(PlayerSpec(cash=cash, income=300.0, lives=150),
                           PlayerSpec(cash=500.0, income=300.0, lives=150)), natural_waves="none")
    ms = build_state(sc, gd)
    p = _player(gd, pos, sink, workers, sample_every)
    p.reset(match_info(ms, gd, 0))
    p.model = None  # payouts: one per 6 s (no belief schedule needed for the planted reports)
    obs = build_observation(ms, gd, 0, ms.config.visibility[0], ms.tick)
    return p, ms, obs


def _bfb_threat(gd: Any, p: Any, obs: Any, *, buy_in: int) -> tuple:
    """test_spend._bfb_threat: a report whose one failing plan is a boosted BFB first affordable in ``buy_in`` ticks
    and its fix (one Bloonchipper at the first book spot), applied to the player."""
    from types import SimpleNamespace

    from bloonsim.decision.player import _Due
    from bloonsim.decision.search import DefenceCandidate, FixReport
    from bloonsim.decision.vulnfinder import ForkOutcome, RushVuln, VulnReport
    from bloonsim.maps_ai.book import load_book, side_spots
    from bloonsim.match.actions import PlaceTower

    t = int(obs.tick)
    plan = SimpleNamespace(key="1xBFBGroup1|allout|boost:first", spacing="allout", purchase_ticks=(t + buy_in,),
                           cost=3000.0)
    v = RushVuln(plan=plan, base=ForkOutcome(verdict="dead", set_key="none", lives_before=150, lives_lost=150),
                 verdict="dead")
    rep = VulnReport(tick=t, me=0, tolerance=5, armed=(), vulns=[v], plans_total=1)
    x, y = side_spots(load_book(), "park", p.info.my_map_side)["Bloonchipper"][0]
    cost = p.knowledge.place_cost("Bloonchipper")
    cand = DefenceCandidate(actions=(PlaceTower("Bloonchipper", x, y),), cost=cost, label="new:Bloonchi")
    fix = FixReport(choice=cand, held_all=True, lives_lost=0, baseline_lost=150)
    needed_by = p._needed_by(obs, [v])
    p._due = [_Due(t, "vuln", (rep, fix, None, 5, False, needed_by))]
    p._apply_due(obs)
    return cand, rep


def _play_spend(gd: Any, pos: Any, sink: Any, workers: int, sample_every: int) -> Any:
    from types import SimpleNamespace

    from bloonsim.decision.player import _Due
    from bloonsim.decision.vulnfinder import ForkOutcome, RushVuln, VulnReport

    case = pos.params["case"]
    spec = SPEND[case]
    rnd = int(spec["round"])
    if case == "fixhold":
        probe, _, _ = _spend_setup(gd, pos, None, 0, 0, rnd, 0.0)
        cash = float(probe.knowledge.place_cost("Bloonchipper")) + float(spec["cash_extra"])
        p, ms, obs = _spend_setup(gd, pos, sink, workers, sample_every, rnd, cash)
        _bfb_threat(gd, p, obs, buy_in=int(spec["buy_in"]))
        p.act(obs)
        due = p._need.needed_by - p.scfg.fix_lead_ticks
        p.act(replace(obs, tick=due - 6))
        p.act(replace(obs, tick=due))
        return p
    p, ms, obs = _spend_setup(gd, pos, sink, workers, sample_every, rnd, float(spec["cash"]))
    _bfb_threat(gd, p, obs, buy_in=int(spec["buy_in"]))
    p.act(obs)
    held = SimpleNamespace(key="1xBFBGroup1|allout|boost:first", spacing="allout", purchase_ticks=(obs.tick,),
                           cost=3000.0)
    safe = VulnReport(tick=obs.tick + 240, me=0, tolerance=5, armed=(), plans_total=1,
                      vulns=[RushVuln(plan=held, base=ForkOutcome(verdict="held", set_key="none"), verdict="held")])
    later = replace(obs, tick=obs.tick + int(spec["safe_after"]))
    p._due = [_Due(later.tick, "vuln", (safe, None, None, 5, False, None))]
    p._apply_due(later)
    p.act(later)
    return p


def play_position(pos: Any, gd: Any, sink: Any, *, workers: int = 0, sample_every: int = 0) -> Any:
    """Play ``pos`` with a ``SearchPlayer`` logging to ``sink``; returns the player (its log closed: the sink holds
    the header, the records and the summary)."""
    if pos.kind == "b3":
        p = _play_b3(gd, pos, sink, workers, sample_every)
    elif pos.kind == "spend":
        p = _play_spend(gd, pos, sink, workers, sample_every)
    else:
        raise SystemExit(f"unknown position kind {pos.kind!r}")
    if p.log is not None:
        p.log.close()
    return p


# ------------------------------------------------------------------------------------------------------------------
# replay and diff
# ------------------------------------------------------------------------------------------------------------------

def record(name: str, gd: Any, *, workers: int = 0, volatile: bool = False, sample_every: int = 0,
           out: str | Path | None = None, behaviour: str | None = None) -> list[dict[str, Any]]:
    """Play the position ``name`` (with ``behaviour`` when given) and return its records (written to ``out`` when
    given)."""
    from bloonsim.decision.declog import FileSink, MemorySink

    pos = position_spec(name, behaviour)
    sink: Any = FileSink(out, volatile=volatile) if out else MemorySink(volatile=volatile)
    play_position(pos, gd, sink, workers=workers, sample_every=sample_every)
    if out:
        from bloonsim.decision.declog import read_log

        return read_log(out)
    return sink.records


def replay(path: str | Path, gd: Any, *, workers: int = 0) -> tuple[list[dict[str, Any]], list[dict[str, Any]],
                                                                   list[str]]:
    """Re-play the position of the log at ``path`` and diff: (original records, replayed records, differences)."""
    from bloonsim.decision.declog import MemorySink, PositionRecord, diff_records, read_log

    orig = read_log(path)
    head = next((r for r in orig if r.get("type") == "header"), None)
    if head is None or not head.get("position"):
        raise SystemExit(f"{path}: no header with a position record (not a planted-position log)")
    pos = PositionRecord.from_dict(head["position"])
    sink = MemorySink(volatile=False)
    play_position(pos, gd, sink, workers=workers)
    return orig, sink.records, diff_records(orig, sink.records)


def _summary(records: list[dict[str, Any]]) -> str:
    n = {}
    for r in records:
        n[r.get("type")] = n.get(r.get("type"), 0) + 1
    return ", ".join(f"{k} {v}" for k, v in sorted(n.items()))


# ------------------------------------------------------------------------------------------------------------------
# two behaviours on a position set (no match)
# ------------------------------------------------------------------------------------------------------------------

def _choice_view(d: dict[str, Any]) -> dict[str, Any]:
    ch = d.get("choices") or {}
    return {"emitted": [(e.get("kind"), e.get("key"), tuple(e.get("actions") or ())) for e in ch.get("emitted") or []],
            "holds": [(h.get("reason"), h.get("key") or h.get("source"), h.get("amount"), h.get("until"))
                      for h in ch.get("holds") or []],
            "eco_held": ch.get("eco_held") or "", "held": list(ch.get("held") or [])}


def _status_view(d: dict[str, Any]) -> dict[str, Any]:
    st = d.get("status") or {}

    def key(name: str, field: str) -> Any:
        v = st.get(name)
        return v.get(field) if isinstance(v, dict) else None

    return {"threat_status": st.get("threat_status"), "armed": st.get("armed"), "need": key("need", "label"),
            "kill_hold": key("kill_hold", "key"), "kill_order": key("kill_order", "label"),
            "kill_pending": key("kill_pending", "key"), "counter": key("counter", "key")}


def _think_view(d: dict[str, Any]) -> list[tuple[str, str]]:
    return [(str(t.get("role") or t.get("kind")), str(t.get("answer"))) for t in d.get("thinks") or []]


def _cand_view(records: list[dict[str, Any]], rows: list[dict[str, Any]] | None = None) -> dict[int, list[tuple]]:
    """tick -> the candidate list (kind, key, rank, open) of every decision record that carries one
    (``DecisionRecord.candidates``, since ``act-candidates``); ``rows`` (``SearchPlayer.spend_records``) is the
    fallback for a log recorded before that."""
    out = {int(r["ids"]["tick"]): [(c.get("kind"), c.get("key"), c.get("rank"), c.get("open"))
                                   for c in r.get("candidates") or []]
           for r in records if r.get("type") == "decision" and r.get("candidates")}
    if not out and rows:
        out = {int(r["tick"]): [(c.get("kind"), c.get("key"), c.get("rank"), c.get("open"))
                                for c in r.get("candidates", [])] for r in rows}
    return out


def _fork_view(records: list[dict[str, Any]]) -> dict[str, list[tuple[str, str]]]:
    """query id -> the plans forked in order with their verdicts (``(plan key | set | offset, verdict)``)."""
    out: dict[str, list[tuple[str, str]]] = {}
    for r in records:
        if r.get("type") != "fork":
            continue
        q = r.get("question") or {}
        plan = (q.get("plan") or {}).get("key")
        label = f"{plan}|{q.get('reaction_set') or ''}|{q.get('start_offset') or 0}"
        out.setdefault(str((r.get("ids") or {}).get("query_id")), []).append((label, str((r.get("answer") or {}).get("verdict"))))
    return out


def compare_records(name: str, ra: list[dict[str, Any]], rb: list[dict[str, Any]],
                    cands_a: list[dict[str, Any]] | None = None, cands_b: list[dict[str, Any]] | None = None) \
        -> dict[str, Any]:
    """The differences between two plays of one position (records of A and B; ``cands_a`` / ``cands_b``: the
    players' ``spend_records``, read only when the records carry no candidates): per decision the candidate list,
    the choices, the status, the think answers and the orders; per query the fork order and the verdicts of the
    plans both judged."""
    da = {r["ids"]["decision_id"]: r for r in ra if r.get("type") == "decision"}
    db = {r["ids"]["decision_id"]: r for r in rb if r.get("type") == "decision"}
    ids = sorted(set(da) | set(db), key=lambda s: int(s[1:]) if s[1:].isdigit() else 0)
    out: dict[str, Any] = {"position": name, "decisions_a": len(da), "decisions_b": len(db),
                           "only_a": [i for i in ids if i not in db], "only_b": [i for i in ids if i not in da],
                           "diverged_at": None, "choices": [], "status": [], "thinks": [], "orders": [],
                           "candidates": [], "fork_order": [], "verdicts": [], "verdicts_after_divergence": []}
    for i in ids:
        if i not in da or i not in db:
            continue
        x, y = da[i], db[i]
        cx, cy = _choice_view(x), _choice_view(y)
        for k in cx:
            if cx[k] != cy[k]:
                out["choices"].append(f"{i} choices.{k}: {cx[k]} vs {cy[k]}")
                if k in ("emitted", "holds") and out["diverged_at"] is None:
                    out["diverged_at"] = i  # from here on the two plays are on different boards / holds
        sx, sy = _status_view(x), _status_view(y)
        for k in sx:
            if sx[k] != sy[k]:
                out["status"].append(f"{i} status.{k}: {sx[k]!r} vs {sy[k]!r}")
        tx, ty = _think_view(x), _think_view(y)
        if tx != ty:
            out["thinks"].append(f"{i} thinks: {tx} vs {ty}")
        if (x.get("orders") or []) != (y.get("orders") or []):
            out["orders"].append(f"{i} orders: {x.get('orders')} vs {y.get('orders')}")
    va, vb = _cand_view(ra, cands_a), _cand_view(rb, cands_b)
    for t in sorted(set(va) | set(vb)):
        if va.get(t) != vb.get(t):
            out["candidates"].append(f"t{t} candidates: {va.get(t)} vs {vb.get(t)}")
    div_tick = int(out["diverged_at"][1:]) if out["diverged_at"] else None
    fa, fb = _fork_view(ra), _fork_view(rb)

    def qtick(q: str) -> int:
        t = q.split("@")[-1]
        return int(t) if t.isdigit() else 0

    for q in sorted(set(fa) | set(fb), key=lambda s: (qtick(s), s)):
        la, lb = fa.get(q, []), fb.get(q, [])
        if [p for p, _ in la] != [p for p, _ in lb]:
            out["fork_order"].append(f"{q}: {len(la)} forks {[p for p, _ in la][:6]}... vs {len(lb)} forks "
                                     f"{[p for p, _ in lb][:6]}...")
        ma, mb = dict(la), dict(lb)
        for p in sorted(set(ma) & set(mb)):
            # a plan inferred (pruned) by one order and forked by the other is an order effect, not a verdict
            if ma[p] != mb[p] and "pruned" not in (ma[p], mb[p]):
                key = "verdicts" if div_tick is None or qtick(q) < div_tick else "verdicts_after_divergence"
                out[key].append(f"{q} {p}: {ma[p]} vs {mb[p]}")
    out["counts"] = {k: len(out[k]) for k in ("only_a", "only_b", "choices", "status", "thinks", "orders",
                                               "candidates", "fork_order", "verdicts", "verdicts_after_divergence")}
    return out


def compare_behaviours(a: str, b: str, positions: list[str], gd: Any, *, workers: int = 0) -> dict[str, Any]:
    """Play every position with behaviour ``a`` and with ``b`` and compare (:func:`compare_records`)."""
    from bloonsim.decision.declog import MemorySink

    out: dict[str, Any] = {"a": a, "b": b, "hashes": {}, "positions": []}
    for name in positions:
        plays = {}
        for tag, beh in (("a", a), ("b", b)):
            pos = position_spec(name, beh)
            sink = MemorySink(volatile=False)
            p = play_position(pos, gd, sink, workers=workers)
            plays[tag] = (sink.records, list(p.spend_records))
            out["hashes"][tag] = p.behaviour.hash
        out["positions"].append(compare_records(name, plays["a"][0], plays["b"][0], plays["a"][1], plays["b"][1]))
    out["counts"] = {k: sum(p["counts"][k] for p in out["positions"]) for k in out["positions"][0]["counts"]} \
        if out["positions"] else {}
    return out


def format_comparison(cmp: dict[str, Any], max_diff: int = 40) -> str:
    lines = [f"behaviours {cmp['a']} ({str(cmp['hashes'].get('a', ''))[:16]}) vs {cmp['b']} "
             f"({str(cmp['hashes'].get('b', ''))[:16]}) on {len(cmp['positions'])} position(s): "
             + ", ".join(f"{k} {v}" for k, v in cmp.get("counts", {}).items())]
    for p in cmp["positions"]:
        lines.append(f"  {p['position']}: decisions {p['decisions_a']} vs {p['decisions_b']}"
                     + (f", diverged at {p['diverged_at']}" if p.get("diverged_at") else ", same choices throughout")
                     + "; " + ", ".join(f"{k} {v}" for k, v in p["counts"].items()))
        shown = 0
        for k in ("verdicts", "candidates", "choices", "status", "thinks", "orders", "fork_order",
                  "verdicts_after_divergence"):
            for d in p[k]:
                if shown >= max_diff:
                    break
                lines.append(f"    [{k}] {d}")
                shown += 1
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log", nargs="?", help="a decision log to re-play (its header's position)")
    ap.add_argument("--record", metavar="POSITION", help="play a position and write its log (see positions)")
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"), help="diff two logs")
    ap.add_argument("--compare-behaviours", nargs=2, metavar=("A", "B"),
                    help="play --positions with behaviour A and with B, report candidate / choice / verdict diffs")
    ap.add_argument("--positions", default="b3:base,spend:fixhold", help="--compare-behaviours: comma-separated")
    ap.add_argument("--behaviour", default=None, help="--record: the behaviour file the player decides with")
    ap.add_argument("--out", help="output file (.jsonl or .jsonl.gz; --compare-behaviours: a JSON report)")
    ap.add_argument("--workers", type=int, default=0, help="fork workers of the player (0 = in process)")
    ap.add_argument("--volatile", action="store_true", help="--record: keep wall times / worker ids and versions")
    ap.add_argument("--sample-every", type=int, default=0, help="also log every n-th cheap decision")
    ap.add_argument("--max-diff", type=int, default=40)
    a = ap.parse_args(argv)
    if a.compare_behaviours:
        import json

        from bloonsim.data.gamedata import load_game_data

        t0 = time.perf_counter()
        cmp = compare_behaviours(a.compare_behaviours[0], a.compare_behaviours[1],
                                 [p.strip() for p in a.positions.split(",") if p.strip()], load_game_data(),
                                 workers=a.workers)
        print(format_comparison(cmp, a.max_diff))
        print(f"{time.perf_counter() - t0:.1f} s on {a.workers} workers")
        if a.out:
            Path(a.out).write_text(json.dumps(cmp, indent=1) + "\n", encoding="utf-8")
            print(f"report -> {a.out}")
        return 0
    if a.compare:
        from bloonsim.decision.declog import diff_records, read_log

        x, y = read_log(a.compare[0]), read_log(a.compare[1])
        diffs = diff_records(x, y)
        print(f"A: {_summary(x)}\nB: {_summary(y)}\n{len(diffs)} differences")
        for d in diffs[: a.max_diff]:
            print("  " + d)
        return 1 if diffs else 0
    from bloonsim.data.gamedata import load_game_data

    gd = load_game_data()
    if a.record:
        t0 = time.perf_counter()
        recs = record(a.record, gd, workers=a.workers, volatile=a.volatile, sample_every=a.sample_every, out=a.out,
                      behaviour=a.behaviour)
        wall = time.perf_counter() - t0
        where = f" -> {a.out} ({Path(a.out).stat().st_size / 1024:.0f} KB)" if a.out else ""
        print(f"{a.record}: {_summary(recs)} in {wall:.1f} s on {a.workers} workers{where}")
        return 0
    if not a.log:
        ap.error("a LOG, --record POSITION or --compare A B")
    t0 = time.perf_counter()
    orig, new, diffs = replay(a.log, gd, workers=a.workers)
    wall = time.perf_counter() - t0
    print(f"{a.log}: {_summary(orig)}; replayed {_summary(new)} in {wall:.1f} s on {a.workers} workers; "
          f"{len(diffs)} differences")
    for d in diffs[: a.max_diff]:
        print("  " + d)
    if a.out:
        from bloonsim.decision.declog import JsonlWriter

        with JsonlWriter(a.out, volatile=False) as w:
            for r in new:
                w.write(r)
        print(f"replayed records -> {a.out}")
    return 1 if diffs else 0


if __name__ == "__main__":
    raise SystemExit(main())
