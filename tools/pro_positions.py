"""Pro positions yardstick (ROADMAP D9 on real pro matches; ``bloonsim.trace.propos``;
``docs/decision/PRO_YARDSTICK_2026-10-30.md``).

Run from any checkout (``<repo>`` = the checkout root)::

    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_positions.py build [--dataset DIR] [--out DIR]
        [--all-rooms | --rooms WORD] [--per-match N] [--matches ID ...]
    python3 -I "<repo>/tools/venv_run.py" "<repo>" tools/pro_positions.py score [--positions DIR] [--behaviour NAME]
        [--max-positions N] [--workers N] [--rooms WORD] [--tag NAME] [--follow-loadout]

* ``build``: every pro record of the dataset (default ``game_data/datasets/real_matches``; ``--all-rooms``: every human
  record but Card Battle, duplicates dropped; ``--rooms WORD``: the records whose room holds WORD) -> its positions
  (rush, leak, place, upgrade), each rebuilt by a forward replay of both players' stored inputs and checked against the
  record's cash / lives samples; writes ``DIR/positions/<tag>.jsonl`` (default tag ``pro``, ``all`` or the room word)
  and ``<tag>_build.json`` (per match: the replay, the first core rejection, the first sample outside the tolerances).
* ``score``: the positions of ``<tag>.jsonl`` (high fidelity, natively forkable, at most ``--max-positions``, shared
  over the kinds) rebuilt again (one replay per match, the stored summaries checked) and scored through the decision
  layer: the kill finder on each rush, the vulnerability finder on each rush and leak, the SearchPlayer with
  ``--behaviour`` (default: champion 0, the default behaviour) at each place / upgrade decision. ``--workers N``: N
  processes, one match at a time each. Writes ``<tag>_score_<behaviour>.json`` and ``.md`` next to the positions.
  ``--follow-loadout``: the SearchPlayer plays the actor's recorded loadout and the pro line of ``(map, loadout)``
  (``propos.score_decision``; a position without a loadout keeps the bare seat, counted ``no_loadout``); the report
  and the markdown header record ``follow_loadout`` and the files are ``<tag>_score_<behaviour>_follow.json`` / ``.md``
  (the default scores are never overwritten).

Per-position checks, never a match evaluation (``docs/AGENT_RULES.md``): the finders get small fork budgets
(``propos.KILL_FORKS`` / ``VULN_FORKS`` forks of ``FORK_SIM_S`` s), the SearchPlayer the ``selfplay`` compute preset for
``DECISION_WINDOW_S`` s per decision position.
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bloonsim.trace import propos as P  # noqa: E402

print = functools.partial(print, flush=True)  # noqa: A001


def _dataset(a: argparse.Namespace) -> Path:
    from bloonsim.trace.dataset import default_dataset_dir

    return Path(a.dataset).expanduser().resolve() if a.dataset else default_dataset_dir()


def _tag(a: argparse.Namespace) -> str:
    if getattr(a, "tag", None):
        return str(a.tag)
    if getattr(a, "all_rooms", False):
        return "all"
    if getattr(a, "rooms", None):
        return str(a.rooms).lower()
    return "pro"


def _out_dir(a: argparse.Namespace, ds: Path) -> Path:
    if getattr(a, "out", None):
        return Path(a.out).expanduser().resolve()
    if getattr(a, "positions", None):
        return Path(a.positions).expanduser().resolve()
    return ds / P.POSITIONS_DIR


# ------------------------------------------------------------------------------------------------------------------
def build(ds: Path, out: Path, *, rooms: str = "pro", tag: str = "pro", per_match: int = P.PER_MATCH,
          matches: list[str] | None = None, recs: list[dict[str, Any]] | None = None,
          inputs: dict[str, Any] | None = None, resync: bool = P.RESYNC) -> dict[str, Any]:
    """The build command (module docstring); ``recs`` / ``inputs`` (match id -> timed actions) replace the dataset
    (tests); ``resync`` False: replay records as participant matches (``propos.is_resync``)."""
    from bloonsim.decision.declog import git_ref
    from bloonsim.trace import dataset as DS

    t0 = time.perf_counter()
    all_recs = recs if recs is not None else DS.load_matches(ds)
    sel, skipped = P.select_records(all_recs, rooms)
    if matches:
        sel = [r for r in sel if r["match_id"] in set(matches)]
    lines: list[dict[str, Any]] = []
    infos = []
    for r in sel:
        acts = inputs[r["match_id"]] if inputs is not None else DS.load_inputs(ds, r["match_id"])[0]
        ls, info = P.build_record(r, acts, per_match=per_match, resync=resync)
        lines += ls
        infos.append(info)
        by = defaultdict(int)
        for x in ls:
            by[x["kind"]] += 1
        print(f"{r['match_id']} {r.get('map')} {info['room']}: {len(ls)} positions {dict(by)}, "
              f"{info['low_fidelity']} low fidelity; sim end {info.get('sim_end')} {info.get('sim_result')}, "
              f"first bad sample {info.get('first_bad_sample')}; {info['wall_s']} s")
    wall = round(time.perf_counter() - t0, 1)
    header = {"code_commit": git_ref("HEAD", short=True), "dataset": str(ds), "rooms": rooms, "tag": tag,
              "resync": bool(resync),
              "per_match": per_match, "matches": [r["match_id"] for r in sel], "skipped": skipped,
              "params": {"outcome_s": P.OUTCOME_S, "fid_samples": P.FID_SAMPLES, "lives_tol": P.LIVES_TOL,
                         "lives_tol_rel": P.LIVES_TOL_REL, "clock_ticks": P.CLOCK_TICKS,
                         "cash_tol_abs": P.CASH_TOL_ABS, "cash_tol_rel": P.CASH_TOL_REL,
                         "leak_window_s": P.LEAK_WINDOW_S, "queue_retry_ticks": P.QUEUE_RETRY_TICKS},
              "wall_s": wall}
    path = P.write_positions(out / f"{tag}.jsonl", header, lines)
    summ = {"header": header, "matches": infos, "positions": len(lines),
            "by_kind": {k: {"n": sum(1 for x in lines if x["kind"] == k),
                            "high_fidelity": sum(1 for x in lines if x["kind"] == k and x["low_fidelity"] is False),
                            "native_ok": sum(1 for x in lines if x["kind"] == k and x["low_fidelity"] is False
                                             and x["native"] is None)}
                        for k in P.KINDS}}
    (out / f"{tag}_build.json").write_text(json.dumps(summ, indent=1, sort_keys=True, default=P._json) + "\n",
                                           encoding="utf-8")
    print(f"wrote {len(lines)} positions to {path} ({wall} s); by kind {summ['by_kind']}")
    return summ


# ------------------------------------------------------------------------------------------------------------------
def _score_match(args: tuple[Any, ...]) -> list[dict]:
    """One match: rebuild the states of its chosen positions, check them, score them (a worker job)."""
    ds_s, lines, behaviour, rec, acts = args[:5]
    resync = bool(args[5]) if len(args) > 5 else P.RESYNC
    follow = bool(args[6]) if len(args) > 6 else False
    kill_model = str(args[7]) if len(args) > 7 else "d9"
    from bloonsim.trace import dataset as DS

    ds = Path(ds_s)
    if acts is None:
        acts = DS.load_inputs(ds, rec["match_id"])[0]
    gd = P.game_data(rec)
    recon = P.replay_record(rec, acts, gd, [x["tick"] for x in lines], resync=resync)
    out = []
    for x in lines:
        ms = recon.states.get(int(x["tick"]))
        if ms is None:
            out.append({"pid": x["pid"], "kind": x["kind"], "error": "state not rebuilt"})
            continue
        diffs = P.state_check(x, ms)
        row = P.score_position(x, ms, gd, behaviour=behaviour, follow_loadout=follow,
                               towers=P.position_loadout(x, rec) if follow else None, kill_model=kill_model)
        if diffs:
            row["state_diffs"] = diffs
        out.append(row)
    return out


def score(ds: Path, pos_dir: Path, *, tag: str = "pro", behaviour: str = "default",
          max_positions: int = P.MAX_POSITIONS, workers: int = 0, recs: list[dict[str, Any]] | None = None,
          inputs: dict[str, Any] | None = None, write: bool = True, follow_loadout: bool = False,
          kill_model: str = "d9", kinds: list[str] | None = None, pids_from: str | None = None) -> dict[str, Any]:
    """The score command (module docstring); ``follow_loadout``: the seat plays the actor's loadout and pro line
    (``propos.score_decision``), the output files get the :data:`FOLLOW_SUFFIX`. [dec-kill-human] ``kill_model``:
    the kill question's defender model (``propos.KILL_MODELS``; not "d9": the files get ``_kill<model>``);
    ``kinds`` (``--kinds rush leak`` or ``rush,leak``): score only the chosen positions of these kinds (the choice
    itself is the full one, so the finder rows are those of a full score); ``pids_from``: a score JSON, only the
    chosen positions whose no-reaction kill fork killed there or that ended in a recorded death (the only
    positions a defender model can change: the no-reaction fork does not depend on it)."""
    from bloonsim.decision.declog import git_ref
    from bloonsim.trace import dataset as DS

    t0 = time.perf_counter()
    header, lines = P.read_positions(pos_dir / f"{tag}.jsonl")
    chosen = P.choose(lines, max_positions)
    if kinds:  # after the choice: the same positions of these kinds as a full score
        chosen = [x for x in chosen if x["kind"] in set(kinds)]
    if pids_from:
        prev = json.loads(Path(pids_from).read_text(encoding="utf-8"))
        keep = {r["pid"] for r in prev.get("rows", []) if r.get("kill")
                and (r["kill"].get("fork_verdict") == "kill" or r["kill"].get("recorded", {}).get("died"))}
        chosen = [x for x in chosen if x["pid"] in keep]
    by_match: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in chosen:
        by_match[x["match_id"]].append(x)
    rec_of = {r["match_id"]: r for r in (recs if recs is not None else DS.load_matches(ds))}
    resync = bool(header.get("resync", False))  # the build's mode (positions built before [resync]: participant)
    jobs = [(str(ds), xs, behaviour, rec_of[m], inputs[m] if inputs is not None else None, resync,
             bool(follow_loadout), str(kill_model)) for m, xs in sorted(by_match.items())]
    rows: list[dict[str, Any]] = []
    print(f"scoring {len(chosen)} of {len(lines)} positions ({len(jobs)} matches, {workers} workers)")
    if int(workers) > 0 and len(jobs) > 1:
        import multiprocessing as mp

        ctx = mp.get_context("spawn")
        with ctx.Pool(min(int(workers), len(jobs))) as pool:
            for res in pool.imap_unordered(_score_match, jobs):
                rows += res
                print(f"  {res[0]['pid'].split(':')[0] if res else '?'}: {len(res)} scored "
                      f"({round(time.perf_counter() - t0)} s)")
    else:
        for j in jobs:
            res = _score_match(j)
            rows += res
            print(f"  {j[3]['match_id']}: {len(res)} scored ({round(time.perf_counter() - t0)} s)")
    wall = round(time.perf_counter() - t0, 1)
    line_of = {x["pid"]: x for x in lines}
    rep = report(rows, line_of, lines, header=header, behaviour=behaviour, wall_s=wall, workers=workers,
                 max_positions=max_positions, commit=git_ref("HEAD", short=True), follow_loadout=follow_loadout)
    rep["kill_model"] = str(kill_model)
    if write:
        jp, mp_ = score_paths(pos_dir, tag, behaviour, follow_loadout)
        if kill_model != "d9" or kinds or pids_from:  # never overwrite the full score's files
            sfx = f"_kill{kill_model}" + ("_sub" if kinds or pids_from else "")
            jp, mp_ = jp.with_name(jp.stem + sfx + jp.suffix), mp_.with_name(mp_.stem + sfx + mp_.suffix)
        jp.write_text(json.dumps(rep, indent=1, sort_keys=True, default=P._json) + "\n", encoding="utf-8")
        mp_.write_text(markdown(rep), encoding="utf-8")
        print(f"wrote {jp} and {mp_} ({wall} s)")
    return rep


#: [follow-loadout] the output file names' suffix of a ``--follow-loadout`` score (never the committed scores' names)
FOLLOW_SUFFIX = "_follow"


def score_paths(pos_dir: Path, tag: str, behaviour: str, follow_loadout: bool = False) -> tuple[Path, Path]:
    """(json, md) paths of a score: ``<tag>_score_<behaviour>[_follow].json`` / ``.md``."""
    bn = behaviour.replace("/", "_").replace(".json", "") + (FOLLOW_SUFFIX if follow_loadout else "")
    return pos_dir / f"{tag}_score_{bn}.json", pos_dir / f"{tag}_score_{bn}.md"


def report(rows: list[dict[str, Any]], line_of: dict[str, dict[str, Any]], lines: list[dict[str, Any]], *,
           header: dict[str, Any], behaviour: str, wall_s: float, workers: int, max_positions: int,
           commit: str | None, follow_loadout: bool = False) -> dict[str, Any]:
    """The JSON report: metrics overall / per map / per room, the build's fidelity counts, the worst disagreements;
    ``follow_loadout`` and ``no_loadout`` (the decision positions scored with the bare seat for want of a loadout)."""
    for r in rows:
        x = line_of.get(r["pid"], {})
        r.setdefault("map", x.get("map"))
        r.setdefault("room", x.get("room"))
        r.setdefault("match_id", x.get("match_id"))
        r.setdefault("round", x.get("round"))
    groups: dict[str, dict[str, list]] = {"map": defaultdict(list), "room": defaultdict(list)}
    for r in rows:
        groups["map"][str(r["map"])].append(r)
        groups["room"][str(r["room"])].append(r)
    fid = {"positions": len(lines), "high_fidelity": sum(1 for x in lines if x.get("low_fidelity") is False),
           "low_fidelity": sum(1 for x in lines if x.get("low_fidelity")),
           "native_refused": sum(1 for x in lines if x.get("low_fidelity") is False and x.get("native")),
           "by_kind": {k: {"n": sum(1 for x in lines if x["kind"] == k),
                           "high": sum(1 for x in lines if x["kind"] == k and x.get("low_fidelity") is False)}
                       for k in P.KINDS},
           "reasons": _reason_counts(lines)}
    return {"schema": "bloonsim-pro-yardstick", "version": 1, "code_commit": commit,
            "positions_commit": header.get("code_commit"), "rooms": header.get("rooms"), "behaviour": behaviour,
            "follow_loadout": bool(follow_loadout), "no_loadout": sum(1 for r in rows if r.get("no_loadout")),
            "budget": {"kill_forks": P.KILL_FORKS, "vuln_forks": P.VULN_FORKS, "fork_sim_s": P.FORK_SIM_S,
                       "decision_window_s": P.DECISION_WINDOW_S, "decision_preset": P.DECISION_PRESET,
                       "max_positions": max_positions, "workers": workers},
            "wall_s": wall_s, "scored": len(rows), "fidelity": fid,
            "metrics": P.metrics(rows),
            "per_map": {k: P.metrics(v) for k, v in sorted(groups["map"].items())},
            "per_room": {k: P.metrics(v) for k, v in sorted(groups["room"].items())},
            "disagreements": disagreements(rows, line_of), "rows": rows}


def _reason_counts(lines: list[dict[str, Any]]) -> dict[str, int]:
    c: dict[str, int] = defaultdict(int)
    for x in lines:
        f = x.get("fidelity") or {}
        for r in f.get("reasons", []):
            key = r.split(" at record tick")[0]
            key = " ".join(w for w in key.split() if not w.replace(".", "").replace("-", "").isdigit())
            c[key] += 1
    return dict(sorted(c.items(), key=lambda kv: -kv[1]))


def cause_of(r: dict[str, Any], x: dict[str, Any]) -> str:
    """The clearest cause of a disagreement, when there is one."""
    causes = []
    lot = [v for v in (x.get("lottery") or []) if v]
    ev = x.get("event") or {}
    for key in ("kill", "vuln"):
        v = r.get(key) or {}
        if v.get("status") == "disagree" and v.get("replay_lost") is not None:
            rec_lost = int(v["recorded"].get("lives_lost") or 0)
            if (int(v["replay_lost"]) > 0) != (rec_lost > 0):
                causes.append(f"engine: the replay of the recorded inputs loses {v['replay_lost']} vs recorded "
                              f"{rec_lost}")
                break
    if ev.get("powers_not_played"):
        causes.append("attacker power the recorded plan cannot play: "
                      + ",".join(sorted({str(p.get('power')) for p in ev['powers_not_played']})))
    if ev.get("extra_sends"):
        causes.append(f"{ev['extra_sends']} attacker sends after the rush inside the window")
    k = r.get("kill") or {}
    if k.get("status") == "disagree" and k.get("horizon_cut"):
        causes.append(f"horizon: the kill fork ended at tick {k.get('fork_end')} with {k.get('lives_taken')} lives "
                      f"taken, the recorded death came at {(ev.get('outcome') or {}).get('death_tick')}")
    if k.get("rejected"):
        causes.append("fork refused sends: " + "; ".join(k["rejected"][:2]))
    resp = (ev.get("reaction") or {}).get("response") or []
    if resp and (r.get("kill", {}).get("status") == "disagree" or r.get("vuln", {}).get("status") == "disagree"):
        kinds = sorted({str(a.get("type")) for a in resp})
        causes.append(f"defender reacted ({len(resp)}: {','.join(kinds)})")
    d = r.get("decision") or {}
    actor = x.get("actor")
    if d and actor is not None and lot and d["human"]["tower"] == (x.get("lottery") or [None, None])[int(actor)]:
        causes.append(f"the human bought its lottery tower {d['human']['tower']}")
    if not d and ev and x.get("players"):
        dl = (x.get("lottery") or [None, None])[int(ev["defender"])]
        if dl and any(t[0] == dl for t in x["players"][int(ev["defender"])]["towers"]):
            causes.append(f"defender holds its lottery tower {dl}")
    if d:
        keys = [str(c.get("key")) for c in d.get("candidates_first") or []]
        if any(k.startswith("line:0:") for k in keys) and int(x.get("round") or 0) > 3:
            causes.append("the bot's line restarts at step 0 mid-match (line progress is not in the state)")
        if d.get("bot") is None:
            causes.append("the bot bought nothing in the window (saving / holding)")
        elif not d.get("same_kind"):
            causes.append(f"bot {d['bot']['kind']} vs human {d['human']['kind']}")
    return "; ".join(causes) or "unclear"


def disagreements(rows: list[dict[str, Any]], line_of: dict[str, dict[str, Any]], n: int = 25) -> list[dict]:
    """The worst disagreements: kill (lethal miss / false kill first, then the lives error), vuln, decisions."""
    out = []
    for r in rows:
        x = line_of.get(r["pid"], {})
        for key in ("kill", "vuln", "decision"):
            v = r.get(key)
            if not v or v.get("status") != "disagree":
                continue
            if key == "kill":
                sev = 1000 * int(v["predicted_lethal"] != v["recorded"]["died"]) + abs(int(v["lives_error"]))
            elif key == "vuln":
                sev = 500 + abs(int(v.get("lives_error") or 0))
            else:
                sev = 100 + int(v.get("spot_px") or 0)
            out.append({"pid": r["pid"], "what": key, "severity": sev, "map": x.get("map"), "room": x.get("room"),
                        "round": x.get("round"), "tick": x.get("tick"),
                        "bot": {k2: v.get(k2) for k2 in ("verdict", "fork_verdict", "predicted_lethal", "lives_taken",
                                                         "predicted_leak", "predicted_leak_bare", "lives_pred",
                                                         "lives_pred_bare", "bot", "plan") if k2 in v},
                        "recorded": v.get("recorded") or v.get("human"), "cause": cause_of(r, x)})
    out.sort(key=lambda d: -d["severity"])
    return out[:n]


def _f(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.3g}"
    return str(v)


def _pr_row(name: str, m: dict[str, Any]) -> str:
    return (f"| {name} | {m['n']} | {m['tp']} | {m['fp']} | {m['fn']} | {m['tn']} | {_f(m['precision'])} | "
            f"{_f(m['recall'])} | {_f(m['accuracy'])} |")


def markdown(rep: dict[str, Any]) -> str:
    m = rep["metrics"]
    fid = rep["fidelity"]
    fl = bool(rep.get("follow_loadout", False))
    L = [f"# Pro yardstick: {rep['rooms']} positions, behaviour `{rep['behaviour']}`"
         + (", seat follows the loadout" if fl else ""), "",
         f"Code `{rep['code_commit']}` (positions built at `{rep['positions_commit']}`); scored {rep['scored']} "
         f"positions in {rep['wall_s']} s on {rep['budget']['workers']} workers; budget {rep['budget']}.", "",
         f"follow_loadout: {fl}" + (f" (decision positions without a loadout, bare seat: "
                                    f"{rep.get('no_loadout', 0)})" if fl else "") + ".", "",
         f"Positions {fid['positions']}: high fidelity {fid['high_fidelity']}, low {fid['low_fidelity']}, "
         f"natively refused {fid['native_refused']}; by kind {fid['by_kind']}.", "",
         "## Kill finder on the recorded rushes (attacker's side)", "",
         "| question | n | tp | fp | fn | tn | precision | recall | accuracy |", "|---|---|---|---|---|---|---|---|---|",
         _pr_row("lethal (robust kill vs recorded death)", m["kill"]["lethal"]),
         _pr_row("leaks (no-reaction fork loses a life vs recorded)", m["kill"]["leak"]), "",
         f"Lives taken (no-reaction fork) - recorded lives lost up to the fork's end: MAE "
         f"{_f(m['kill']['lives_mae'])}, bias {_f(m['kill']['lives_bias'])}; unjudged {m['kill']['unjudged']}; "
         f"lethal misses cut by the fork horizon {m['kill']['horizon_cut']}.", "",
         "## Vulnerability finder (defender's side, tolerance 0)", "",
         "| question | n | tp | fp | fn | tn | precision | recall | accuracy |", "|---|---|---|---|---|---|---|---|---|",
         _pr_row("breaks with the bot's reactions vs leaked", m["vuln"]["with_reactions"]),
         _pr_row("breaks without reactions vs leaked", m["vuln"]["bare"]),
         _pr_row("rush positions (with reactions)", m["vuln"]["rush_positions"]),
         _pr_row("leak positions (with reactions; all leaked)", m["vuln"]["leak_positions_recall"]),
         *([_pr_row("profile tolerance: breaks beyond it vs lost more than it", m["vuln"]["profile_tolerance"])]
           if m["vuln"].get("profile_tolerance") else []), "",
         *([f"Vote: {m['vuln']['vote']['samples']} RNG samples, rule {m['vuln']['vote']['rule']}, "
            f"{m['vuln']['vote']['changed']} positions whose verdict the vote changed.", ""]
           if m["vuln"].get("vote") else []),
         f"Unjudged {m['vuln']['unjudged']}. (No lives error here: a vulnerability fork stops once the tolerance "
         "breaks, so its lives lost are a lower bound, not a prediction.)", "",
         "## SearchPlayer at the human decisions", "",
         "| kind | n | bot acted | same kind | same tower | spot px median (same tower) | timing delta s median | "
         "human tower in candidates | rank median |", "|---|---|---|---|---|---|---|---|---|"]
    for k in ("place", "upgrade"):
        d = m[k]
        L.append(f"| {k} | {d['n']} | {d['bot_acted']} | {_f(d['same_kind']['rate'])} ({d['same_kind']['n']}) | "
                 f"{_f(d['same_tower']['rate'])} | {_f(d['spot_px_median'])} | {_f(d['timing_delta_s_median'])} | "
                 f"{_f(d['in_candidates']['rate'])} ({d['in_candidates']['n']}) | {_f(d['candidate_rank_median'])} |")
    L += ["", f"Errors: {m['errors']}.", "", "## Per map", "",
          "| map | kill lethal acc (n) | kill leak acc | vuln acc (n) | place same tower | upgrade same tower |",
          "|---|---|---|---|---|---|"]
    for name, g in rep["per_map"].items():
        L.append(_group_row(name, g))
    L += ["", "## Per arena room", "",
          "| room | kill lethal acc (n) | kill leak acc | vuln acc (n) | place same tower | upgrade same tower |",
          "|---|---|---|---|---|---|"]
    for name, g in rep["per_room"].items():
        L.append(_group_row(name, g))
    L += ["", "## Worst disagreements", "", "| position | what | round | bot | recorded | cause |", "|---|---|---|---|---|---|"]
    for d in rep["disagreements"]:
        L.append(f"| {d['pid']} | {d['what']} | {d['round']} | {_brief(d['bot'])} | {_brief(d['recorded'])} | "
                 f"{d['cause']} |")
    L += ["", "## Fidelity reasons (low-fidelity positions)", ""]
    L += [f"- {k}: {v}" for k, v in list(fid["reasons"].items())[:15]]
    return "\n".join(L).rstrip() + "\n"


def _group_row(name: str, g: dict[str, Any]) -> str:
    kl, kk, va = g["kill"]["lethal"], g["kill"]["leak"], g["vuln"]["with_reactions"]
    return (f"| {name} | {_f(kl['accuracy'])} ({kl['n']}) | {_f(kk['accuracy'])} | {_f(va['accuracy'])} ({va['n']}) | "
            f"{_f(g['place']['same_tower']['rate'])} ({g['place']['n']}) | {_f(g['upgrade']['same_tower']['rate'])} "
            f"({g['upgrade']['n']}) |")


def _brief(d: Any) -> str:
    if not isinstance(d, dict):
        return _f(d)
    return ", ".join(f"{k}={_brief(v) if isinstance(v, dict) else _f(v)}" for k, v in d.items() if v is not None)


# ------------------------------------------------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--dataset", default=None)
    b.add_argument("--out", default=None, help="positions dir (default DATASET/positions)")
    g = b.add_mutually_exclusive_group()
    g.add_argument("--all-rooms", action="store_true")
    g.add_argument("--rooms", default=None, help="a word the room name must hold (e.g. ceramic)")
    b.add_argument("--per-match", type=int, default=P.PER_MATCH)
    b.add_argument("--matches", nargs="*", default=None)
    b.add_argument("--tag", default=None)
    b.add_argument("--no-resync", action="store_true",
                   help="replay records as participant matches (no mirror inputs; the 2026-10-30 first build)")
    s = sub.add_parser("score")
    s.add_argument("--dataset", default=None)
    s.add_argument("--positions", default=None, help="positions dir (default DATASET/positions)")
    s.add_argument("--behaviour", default="default")
    s.add_argument("--max-positions", type=int, default=P.MAX_POSITIONS)
    s.add_argument("--workers", type=int, default=0)
    s.add_argument("--all-rooms", action="store_true")
    s.add_argument("--rooms", default=None)
    s.add_argument("--tag", default=None)
    s.add_argument("--follow-loadout", action="store_true",
                   help="the seat plays the actor's recorded loadout and its pro line (files get the _follow suffix)")
    s.add_argument("--kill-model", default="d9", choices=P.KILL_MODELS,
                   help="the kill question's defender model (human: decision/humanreact.py)")
    s.add_argument("--kinds", nargs="*", default=None,
                   help="score only the chosen positions of these kinds (e.g. rush leak, or rush,leak)")
    s.add_argument("--pids-from", default=None,
                   help="a score JSON: only its positions whose no-reaction kill fork killed or that ended in a death")
    a = ap.parse_args(argv)
    ds = _dataset(a)
    if a.cmd == "build":
        rooms = "all" if a.all_rooms else (a.rooms or "pro")
        build(ds, _out_dir(a, ds), rooms=rooms, tag=_tag(a), per_match=a.per_match, matches=a.matches,
              resync=not a.no_resync)
        return 0
    rep = score(ds, _out_dir(a, ds), tag=_tag(a), behaviour=a.behaviour, max_positions=a.max_positions,
                workers=a.workers, follow_loadout=a.follow_loadout, kill_model=a.kill_model,
                kinds=[k.strip() for item in (a.kinds or []) for k in item.split(",") if k.strip()] or None,
                pids_from=a.pids_from)
    print(markdown(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
