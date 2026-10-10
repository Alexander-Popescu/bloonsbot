"""Regenerate ``tests/conformance/research_tables.py`` from the research markdown tables.  [WS8]

Usage (from the worktree root):
    python -I <venv_run.py> <root> tests/conformance/_gen_research_tables.py

The generated module pins the research numbers the conformance suite checks (sends, rounds, powers, maps, tower
base costs and combo costs). Pinning them (instead of parsing markdown at test time) keeps a research edit from
silently changing an expectation: regenerate and review the diff.
"""

from __future__ import annotations

import pprint
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RES = ROOT / "research"
OUT = Path(__file__).with_name("research_tables.py")


def rows(text: str) -> list[list[str]]:
    out = []
    for line in text.splitlines():
        if line.startswith("|") and not re.match(r"^\|[-| ]+\|$", line):
            out.append([c.strip() for c in line.strip().strip("|").split("|")])
    return out


def num(s: str) -> float | int:
    s = s.replace("**", "").strip()
    v = float(s)
    return int(v) if v.is_integer() and "." not in s else v


def sends() -> list[tuple]:
    text = (RES / "bloon_sends.md").read_text()
    sec = text.split("## Table 1", 1)[1].split("## Table 2", 1)[0]
    out = []
    for r in rows(sec):
        if not r[0].isdigit():
            continue
        # #, Type, Bloon, Qty, Interval, Duration, Cost, IncomeChange, UnlockFile, EffUnlock, Camo, Regrow, Both
        camo = None if r[10].startswith("n/a") else num(r[10])
        regrow = None if r[11].startswith("n/a") else num(r[11])
        both = None if r[12].startswith("n/a") else num(r[12])
        out.append((r[1], r[2], num(r[3]), num(r[4]), num(r[6]), num(r[7]), num(r[8]), num(r[9]), camo, regrow,
                    both))
    return out


def rounds() -> list[tuple]:
    text = (RES / "rounds.md").read_text()
    sec = text.split("## 4. Round summary", 1)[1].split("## 5.", 1)[0]
    out = []
    for r in rows(sec):
        if not r[0].isdigit():
            continue
        # Round, Hint, Groups, Bloons, Types, Camo, Regrow, RBE, ScaledRBE, Window, CumRBE, CumScaled
        out.append((int(r[0]), int(r[2]), int(r[3]), r[5] == "yes", r[6] == "yes", int(r[7]), int(r[8]),
                    float(r[9])))
    return out


def waves() -> list[tuple]:
    text = (RES / "rounds.md").read_text()
    sec = text.split("## 5. Bloon groups", 1)[1].split("### First natural", 1)[0]
    out = []
    for r in rows(sec):
        if not r[0].isdigit():
            continue
        # Round, #, Bloon, Flags, Count, StartRaw, DurRaw, StartEff, DurEff, IntervalEff, First, Last, RBE
        out.append((int(r[0]), r[2], r[3], int(r[4]), float(r[5]), float(r[6]), float(r[11])))
    return out


def powers() -> list[tuple]:
    text = (RES / "economy_and_rules.md").read_text()
    sec = text.split("- Per-power Count/Min/Max", 1)[1].split("## 10.", 1)[0]
    out = []
    for r in rows(sec):
        for name, c, mn, mx in ((r[0], r[1], r[2], r[3]), (r[5], r[6], r[7], r[8]) if len(r) > 8 else ("", "", "", "")):
            name = name.strip()
            if not name or name.startswith("Power") or name.startswith("(") or not c or not c.isdigit():
                continue
            name = name.split(" (")[0]
            for n in name.split(" / "):
                n = n.strip()
                if "_" not in n:  # "TrackPower_RedHotSpikes / BetterBundles / ..." shorthand
                    n = name.split("_")[0] + "_" + n
                out.append((n, int(c), num(mn), num(mx)))
    return out


def maps() -> list[tuple]:
    text = (RES / "maps" / "_index.md").read_text()
    sec = text.split("## Table", 1)[1]
    out = []
    for r in rows(sec):
        m = re.match(r"\[(\w+)\]", r[0])
        if not m:
            continue
        name = m.group(1)
        nat = [float(x) for x in r[4].split(" / ")[0].split("/")]
        sent = float(r[6].split(" / ")[0])
        send_node = None
        mm = re.search(r"sends on node (\d+)", r[12])
        if mm:
            send_node = int(mm.group(1))
        out.append((name, r[1], int(r[3]), tuple(nat), sent, send_node, r[8] == "yes"))
    return out


def towers() -> tuple[dict[str, int], dict[str, dict[str, tuple[int, int]]]]:
    base: dict[str, int] = {}
    combos: dict[str, dict[str, tuple[int, int]]] = {}
    for p in sorted((RES / "towers").glob("*.md")):
        if p.name.startswith("_"):
            continue
        text = p.read_text()
        name = re.search(r"`(\w+)`", text.splitlines()[0]).group(1)
        m = re.search(r"^\| BaseCost \| (\d+) \|", text, re.M)
        base[name] = int(m.group(1))
        cs: dict[str, tuple[int, int]] = {}
        for line in text.splitlines():
            mm = re.match(r"^\| (\d)[-/](\d) \| (?:- \| )?(\d+) \| (\d+) \|", line)
            if mm:
                key = f"{mm.group(1)}/{mm.group(2)}"
                val = (int(mm.group(3)), int(mm.group(4)))
                if val[1] != int(val[0] * 0.8):  # not a (Cost, Sell) table (e.g. Village (cost, range) rows)
                    continue
                if key in cs and cs[key] != val:
                    print(f"conflict {name} {key}: {cs[key]} vs {val}", file=sys.stderr)
                cs.setdefault(key, val)
        combos[name] = cs
    return base, combos


def main() -> None:
    base, combos = towers()
    parts = [
        '"""Research numbers pinned for the conformance suite (GENERATED by _gen_research_tables.py; do not edit).',
        "",
        "Sources: research/bloon_sends.md Table 1, research/rounds.md §4-5, research/economy_and_rules.md §9,",
        "research/maps/_index.md, research/towers/*.md (BaseCost; combo Cost/Sell tables).",
        '"""',
        "",
        "# (type, bloon, qty, interval, cost, income_change, unlock_file, unlock_effective, camo$, regrow$, both$)",
        f"SENDS = {pprint.pformat(sends(), width=118)}",
        "",
        "# (round, groups, bloons, camo, regrow, base_rbe, scaled_rbe, window_s)",
        f"ROUNDS = {pprint.pformat(rounds(), width=118)}",
        "",
        "# (round, bloon, flags, count, start_raw, dur_raw, last_spawn_s)",
        f"WAVES = {pprint.pformat(waves(), width=118)}",
        "",
        "# (power, count, min_cooldown, max_cooldown)",
        f"POWERS = {pprint.pformat(powers(), width=118)}",
        "",
        "# (map, display, natural_routes, natural_lengths_left, sent_length_left, send_node|None, water)",
        f"MAPS = {pprint.pformat(maps(), width=118)}",
        "",
        f"TOWER_BASE_COST = {pprint.pformat(base, width=118)}",
        "",
        "# tower -> 'p1/p2' -> (total cost, sell)",
        f"TOWER_COMBOS = {pprint.pformat(combos, width=118)}",
        "",
    ]
    OUT.write_text("\n".join(parts))
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
