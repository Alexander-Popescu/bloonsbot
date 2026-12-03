"""The port ledger: every game function on the simulation step path and what the simulator has for it.

    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/ida_ledger.py classes   # candidate classes, counts, bytes
    PYTHONHASHSEED=0 python3 "<main>/tools/venv_run.py" "<worktree>" tools/ida_ledger.py build     # docs/simulator/ida/ledger.tsv + LEDGER.md

Inputs (from `tools/ida_run.py --db ledger2`): `size ::` (every function whose demangled name has a `::`, with its
size) and `callees @roots --depth 60` (the call graph from the step roots and every method of the seed classes); `build`
runs the callees walk when its output is missing. The function set = the seed classes' methods + everything reached
from the roots and those methods through direct calls, not walking into a function left out by name.
"""
from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ida_run  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DB = "ledger2"
OUT = ida_run.DB_DIR / f"out_{DB}"
SIZES = OUT / "size_0x100213f60.txt"
ROOTS_FILE = OUT / "ledger_roots.txt"
CALLEES = OUT / ("callees_" + "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in f"@{ROOTS_FILE}")[:120]
                 + ".txt")
STEP_ROOTS = ["0x100213f60", "0x10021414a", "0x1000c4718"]  # CGame::Process, CGame::ProcessGame, CGameSystemPointers::Process
DOCS = ROOT / "docs" / "simulator"
NOTES = sorted((DOCS / "ida").glob("*.md")) + [DOCS / "engine_semantics.md"]

# Seed classes: every method of a class whose name matches (the vtable entries of these classes are their own methods,
# a base class's methods or __cxa_pure_virtual, so the name listing covers them).
SEED = re.compile(r"^(CGame|CGameSystemPointers|CGameProfile|CGameRules|CMap|CBloon\w*|C\w*StatusEffect|CTower\w*|"
                  r"CBaseTower|C\w*Tower|CWeapon\w*|C\w*Task|CProjectile\w*|C\w*Movement|CAircraft\w*|CRound\w*|"
                  r"C\w*Wave\w*|CPath\w*|C\w*PathModifier|C\w*Power\w*|PowerUseTracker|C\w*Factory|CModifier\w*|"
                  r"C\w*Modifier|CCollectable\w*|C\w*Collectable|CSubTower\w*|C\w*Boost\w*|CDamage\w*|CHarpoon\w*|"
                  r"CBasePositionableObject|MATHS|CRandom\w*|CEventManager)$")

# Left out by name (first match wins): category -> pattern on the demangled name.
LEFT_OUT = [
    ("library (std, boost, libc, runtime)", r"^(std::|boost::|__|_[a-z]|json_spirit|utf8::|operator |___|"
                                             r"CryptVar_|CCryptVar|CCryptStore)"),
    ("drawing / animation", r"Draw|Render|Sprite|Particle|PARTICLES|Texture|Quad|RGBA|Colour|Color|Font|Shader|Camera|"
                            r"Animation|Transition|Graphic|Atlas|Visual|Flash|Fade|Tint|Glow|Shadow"),
    ("sound", r"Sound|Audio|Music|SFX"),
    ("network", r"Network|LegacyNet|Socket|Http|Lobby|Matchmak|Tournament|Server|Online"),
    ("Steam", r"Steam"),
    ("UI", r"UI|Button|Screen|Popup|Panel|Menu|Hud|HUD|Label|Dialog|Window|Tooltip|Widget|Scroll|Touch|Mouse|"
           r"Keyboard|Cursor|Icon|Badge"),
    ("file IO", r"File|Json|JSON|Xml|XML|Archive|Serialis|Serializ|Stream"),
    ("logging / analytics", r"Logging|Analytics|Debug|Cheat|Hack"),
    ("app / meta (profile, store, ads, social, data lists, text, XML)",
     r"PlayerProfile|BloonsTD5Game|_Ad|\bNK|NLeaderboard|Leaderboard|Gift|PowerTree|StringHelper|ticpp|Premium|"
     r"\bCLoc\b|GraphEditor|PathEditor|RoomInfo|RoomData|BattleCard|BA_|CBankData|Connection|RuleSetDataList|"
     r"CrossPromo|Profanity|SpecialEvent|TowerShop|\bCApp\b|PubSub|MD5|Guild|SKU|WebView|\bCCore\b|DataList|"
     r"StoreInterface|SaveModule|MessageQueue|Endpoints|Chat|Notification|Achievement|Mission|Quest|Medal|"
     r"Login|Purchase|Localis|TextObject|CMatrix|ExplodedPopping|SkinData|InfoBox|ListItem|StartDisplay|Sandbox|"
     r"Unlocked|Tutorial|CLab|Promo|Inbox|Friend|Social|Facebook|Twitter"),
    ("memory (destructors, allocation)", r"::~|Alloc|DecRef|IncRef|DeleteUnreferenced"),
]
LEFT_RE = [(c, re.compile(p)) for c, p in LEFT_OUT]
# A reached class of game objects joins with all its methods (its virtual methods are called through its vtable);
# a reached function of any other class joins alone.
JOIN = re.compile(r"(StatusEffect|Task|Movement|Bloon|Modifier|Tower|Weapon|Aircraft|Projectile|Wave|Collectable)$")

# Sim code per class: (python file:function, C++ file:function), by grepping the sim for the class / task / key name.
SIM: dict[str, tuple[str, str]] = {}


def qual(dem: str) -> tuple[str, str]:
    """(class, method) of a demangled name: the qualifier before the last top-level `::` ahead of the argument list."""
    depth, cut, i = 0, -1, 0
    head = dem
    for j, ch in enumerate(dem):
        if ch in "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        elif ch == "(" and depth == 0:
            head = dem[:j]
            break
    while i < len(head) - 1:
        ch = head[i]
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        elif depth == 0 and head[i:i + 2] == "::":
            cut = i
        i += 1
    return (head[:cut], head[cut + 2:]) if cut >= 0 else ("", head)


def load_sizes() -> dict[int, tuple[int, str]]:
    funcs = {}
    for line in SIZES.read_text(errors="replace").splitlines():
        p = line.split(" ", 2)
        if len(p) == 3 and p[0].startswith("0x"):
            rest = p[2].split("  ", 1)
            funcs[int(p[0], 16)] = (int(p[1]), rest[1] if len(rest) > 1 else rest[0])
    return funcs


def left_out(dem: str) -> str:
    """The category a function is left out by, from its qualified name without the argument list."""
    c, m = qual(dem)
    name = f"{c}::{m}" if c else m
    return next((cat for cat, r in LEFT_RE if r.search(name)), "")


def classes() -> None:
    by = defaultdict(lambda: [0, 0])
    for size, dem in load_sizes().values():
        c = qual(dem)[0]
        if SEED.match(c.split("::")[0]) and not left_out(c):
            by[c][0] += 1
            by[c][1] += size
    for c, (n, b) in sorted(by.items()):
        print(f"{c}\t{n}\t{b}")
    print(f"{len(by)} classes, {sum(v[0] for v in by.values())} functions, {sum(v[1] for v in by.values())} bytes")


BOT = ["CBaseTower", "CTowerManager", "CWeapon", "CWeaponSlot", "CWeaponTask", "CWeaponTaskManager",
       "CWeaponTaskMovement", "CProjectile", "CForwardMovement", "CTargetMovement", "CReturnToSenderMovement", "CBloon",
       "CBloonManager", "CStatusEffect", "CModifierStack", "CTowerStatModifier", "CTowerFactory", "CWeaponFactory",
       "CUpgradeFactory", "CBasePositionableObject",
       "CMultiFireTask", "CChainWeaponTask", "CAreaOfEffectTask", "CApplyDamageTask", "CApplyStatusEffectTask",
       "CMoveToPathStatusEffect", "CTempestTornadoStatusEffect", "CLaunchAircraftTask", "CTimerFireTask", "CEffectTask",
       "CAircraft", "CAircraftManager",  # Monkey Apprentice weapons (WeaponDefinitions/MonkeyApprentice)
       "CBloonStore", "CCollectCollectableTask", "CBloonChipperSuckStatusEffect", "CShredBloon", "CVacStatusEffect",
       "CHoldBloonStatusEffect",  # Bloonchipper (WeaponDefinitions/Bloonchipper)
       "CMotionCurveMovement", "CMoveOnCurveStatusEffect",
       "CRandomFireTask", "CCollectableTask", "CTextEffectTask", "CIncomeChangeTask",  # Banana Farm
       "CGame", "CGameSystemPointers", "CGameProfile", "CRoundManager", "CRound", "CBloonWave", "CPathManager", "CPath",
       "(free functions)"]  # the step loop, cash / lives, rounds and paths the three run under
SIM_PY = [p for d in ("engine", "match", "data", "fast") for p in sorted((ROOT / "bloonsim" / d).rglob("*.py"))] + \
    [ROOT / "bloonsim" / f for f in ("rng.py", "f32.py", "constants.py")]
SIM_CPP = sorted((ROOT / "bloonsim" / "cpp").rglob("*.cpp")) + sorted((ROOT / "bloonsim" / "cpp").rglob("*.h"))
CPP_DEF = re.compile(r"^[A-Za-z_][\w:<>,\s\*&]*?\b([A-Za-z_]\w*)\s*\([^;]*$")
PY_DEF = re.compile(r"^\s*(?:def|class)\s+(\w+)")
SKIP_LINE = re.compile(r"not re-read|not read|not traced|UNKNOWN|INFERRED|Not done")


def parse_callees(path: Path):
    names, edges, virt = {}, defaultdict(list), defaultdict(int)
    cur = None
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith("    -> "):
            edges[cur].append(int(line[7:], 16))
        elif line.startswith("    "):
            virt[cur] += 1
        else:
            p = line.split(" ", 3)
            if len(p) == 4 and p[1].startswith("0x"):
                cur = int(p[1], 16)
                rest = p[3].split("  ", 1)
                names[cur] = (int(p[2]), rest[1] if len(rest) > 1 else rest[0])
    return names, edges, virt


def sim_index(files: list[Path], is_py: bool):
    """Per file its lines and, per line, the sim function the line belongs to (a top-level comment: the next one)."""
    idx = []
    for f in files:
        lines = f.read_text(errors="replace").splitlines()
        defs = []
        for s in lines:
            m = PY_DEF.match(s) if is_py else (CPP_DEF.match(s) if s[:1].isalpha() and not
                                                 re.match(r"(if|for|while|return|else|switch|case)\b", s) else None)
            defs.append(m.group(1) if m else "")
        owner, last = [], ""
        for d in defs:
            last = d or last
            owner.append(last)
        nxt = ""
        for i in range(len(lines) - 1, -1, -1):
            nxt = defs[i] or nxt
            if lines[i].startswith("#" if is_py else "//"):
                owner[i] = nxt or owner[i]
        idx.append((f.relative_to(ROOT).as_posix(), lines, owner))
    return idx


def sim_find(idx, keys: list[str]) -> str:
    """file:function of the first line naming a key, a line inside a function before a module-level one."""
    for k in keys:
        r = re.compile(r"(?<![\w])" + re.escape(k) + r"(?![\w])")
        module = ""
        for rel, lines, owner in idx:
            for i, s in enumerate(lines):
                if r.search(s):
                    if owner[i]:
                        return f"{rel}:{owner[i]}"
                    module = module or f"{rel}:(module)"
        if module:
            return module
    return ""


def class_keys(cls: str) -> list[str]:
    """Names the sim may use for a class: the class, its JSON type name (C + name + Task/StatusEffect/Movement)."""
    keys = [cls]
    base = re.sub(r"^C", "", cls)
    for suf in ("WeaponTask", "StatusEffect", "Movement", "Task"):
        if base.endswith(suf) and len(base) > len(suf):
            k = base[: -len(suf)]
            keys += [f'"{k}"', f"'{k}'"]
            if suf == "WeaponTask":
                keys += [f'"{k}Tasks"']
            break
    return keys


def notes_index():
    """addr -> 'note.md §section' for every function address a note names on a line not marked unread."""
    cite = {}
    for note in NOTES:
        sec = ""
        for s in note.read_text(errors="replace").splitlines():
            if s.startswith("#"):
                sec = s.lstrip("# ").strip()[:60]
                continue
            if SKIP_LINE.search(s) or re.match(r"(Not done|Doubts)", sec):
                continue
            for a in re.findall(r"0x(10[0-9a-fA-F]{7})\b", s):
                cite.setdefault(int(a, 16), f"{note.relative_to(DOCS).as_posix()} § {sec}")
    return cite


def build() -> None:
    if not CALLEES.exists():
        sys.exit(f"missing {CALLEES}: run ida_run.py --db {DB} callees @{ROOTS_FILE} --depth 1")
    names, edges, virt = parse_callees(CALLEES)
    cls_of = {a: qual(dem) for a, (_, dem) in names.items()}
    methods = defaultdict(list)
    for a, (c, _) in cls_of.items():
        methods[c].append(a)
    # Closure: the step roots and the seed classes; a class one of whose methods is reached joins with all its methods;
    # a function left out by name is recorded and not walked into.
    todo = [int(r, 16) for r in STEP_ROOTS] + [a for c, ms in methods.items() if c and SEED.match(c) for a in ms]
    seen, outside, classes_in = set(), {}, set()
    while todo:
        a = todo.pop()
        if a in seen or a not in names:
            continue
        seen.add(a)
        c, _ = cls_of[a]
        cat = left_out(names[a][1])
        if cat and (not c or left_out(c) or c not in classes_in and not SEED.match(c)):
            outside[a] = cat
            continue
        if c and c not in classes_in and (SEED.match(c) or JOIN.search(c)):
            classes_in.add(c)
            for x in methods[c]:
                if outside.pop(x, None):
                    seen.discard(x)
            todo += methods[c]
        if not cat:
            todo += edges.get(a, [])
    rows = [a for a in seen if a not in outside]
    cite = notes_index()
    py, cpp = sim_index(SIM_PY, True), sim_index(SIM_CPP, False)
    cls_sim = {}
    out = []
    for a in sorted(rows, key=lambda x: (cls_of[x][0], cls_of[x][1], x)):
        size, dem = names[a]
        c, m = cls_of[a]
        cname = c or "(free functions)"
        if c not in cls_sim:
            keys = class_keys(c) if c else []
            cls_sim[c] = (sim_find(py, keys), sim_find(cpp, keys))
        exact = [f"{c}::{m}"] if c else [m]
        sp, sc = sim_find(py, exact) or cls_sim[c][0], sim_find(cpp, exact) or cls_sim[c][1]
        cat = left_out(dem)
        if cat:
            status, note = "not-gameplay", f"name: {cat}"
        elif a in cite:
            status, note = "verified", cite[a]
        elif sp or sc:
            status, note = "modelled-unverified", ""
        else:
            status, note = "not-modelled", ""
        out.append((f"0x{a:x}", size, cname, m, status, sp, sc, note, virt.get(a, 0), dem))
    write(out, outside, names)


STATUSES = ["verified", "modelled-unverified", "not-modelled", "not-gameplay"]


def write(out, outside, names) -> None:
    tsv = DOCS / "ida" / "ledger.tsv"
    with open(tsv, "w") as fh:
        fh.write("address\tsize\tclass\tmethod\tstatus\tsim_py\tsim_cpp\tnote\tvirtual_calls\tdemangled\n")
        for r in out:
            fh.write("\t".join(str(x).replace("\t", " ") for x in r) + "\n")
    tot = {s: [0, 0] for s in STATUSES}
    per = defaultdict(lambda: {s: [0, 0] for s in STATUSES})
    for r in out:
        tot[r[4]][0] += 1
        tot[r[4]][1] += r[1]
        per[r[2]][r[4]][0] += 1
        per[r[2]][r[4]][1] += r[1]
    left = defaultdict(lambda: [0, 0])
    for a, cat in outside.items():
        left[cat][0] += 1
        left[cat][1] += names[a][0]

    def todo_bytes(c):
        return per[c]["modelled-unverified"][1] + per[c]["not-modelled"][1]
    bot = [c for c in BOT if c in per]
    rest = sorted((c for c in per if c not in BOT), key=todo_bytes, reverse=True)
    order = sorted(bot, key=todo_bytes, reverse=True) + rest
    L = ["# Port ledger: the game's simulation functions and what the simulator has for each", "",
         "Generated by `tools/ida_ledger.py build` from `tools/ida_run.py --db ledger2` (`size ::`, `callees @roots "
         "--depth 1`); one row per function in `ledger.tsv`.", "",
         "Function set: `CGame::Process` @0x100213f60, `CGame::ProcessGame` @0x10021414a, `CGameSystemPointers::Process` "
         "@0x1000c4718 and every method of the seed classes (`SEED` in the tool: bloons, statuses, towers, weapons, "
         "tasks, projectiles and movements, aircraft, rounds and waves, paths, powers, profile, rules, map, factories, "
         "modifiers, collectables), then everything they call directly; a reached class of game objects (`JOIN`: a name "
         "ending in StatusEffect, Task, Movement, Bloon, Modifier, Tower, Weapon, Aircraft, Projectile, Wave or "
         "Collectable) joins with all its methods, which covers the virtual methods the step code calls through those "
         "objects' vtables (a vtable's entries are the class's own methods, a base class's methods or "
         "`__cxa_pure_virtual`); a reached function of any other class joins alone. A function left out by name "
         "(table below) is not walked into. Calls through a vtable are not resolved per call site; their count per "
         "function is the `virtual_calls` column.", "",
         "Status: `verified` = the function's address is named in `docs/simulator/ida/*.md` or "
         "`docs/simulator/engine_semantics.md` on a line not marked not read / INFERRED / UNKNOWN and outside a "
         "\"Not done\" / \"Doubts\" section (the note column cites it); `modelled-unverified` = the sim has code found by "
         "grepping it for `Class::Method`, the class name or its JSON type name (`\"AreaOfEffect\"` for "
         "CAreaOfEffectTask); `not-modelled` = no hit; `not-gameplay` = a method of a ledger class whose name is "
         "drawing / UI / sound / network / file / memory (the note gives the category).", "",
         "## Totals", "", "| status | functions | bytes |", "|---|---:|---:|"]
    L += [f"| {s} | {tot[s][0]} | {tot[s][1]} |" for s in STATUSES]
    L += [f"| all | {sum(v[0] for v in tot.values())} | {sum(v[1] for v in tot.values())} |", "",
          "## Left out by name (called from the set, not walked into)", "", "| category | functions | bytes |",
          "|---|---:|---:|"]
    L += [f"| {c} | {n} | {b} |" for c, (n, b) in sorted(left.items(), key=lambda kv: -kv[1][1])]
    L += ["", "## Port order", "",
          "Classes by bytes of `modelled-unverified` + `not-modelled`. First the classes the bot's three towers run "
          "through (`BOT` in the tool: the Monkey Apprentice's, Bloonchipper's and Banana Farm's weapon tasks, "
          "statuses and movements from `WeaponDefinitions/<tower>/*.weapon`, and the step loop, profile, round, path, "
          "tower, weapon, task, projectile, bloon and status classes under them); then every other class, lowest "
          "priority. Per class: functions / bytes per status.", "",
          "| # | class | bot | to port (bytes) | verified | modelled-unverified | not-modelled | not-gameplay |",
          "|---:|---|---|---:|---|---|---|---|"]
    for i, c in enumerate(order, 1):
        p = per[c]
        L.append(f"| {i} | {c} | {'yes' if c in BOT else ''} | {todo_bytes(c)} | " +
                 " | ".join(f"{p[s][0]} / {p[s][1]}" for s in STATUSES) + " |")
    (DOCS / "ida" / "LEDGER.md").write_text("\n".join(L) + "\n")
    print("\n".join(L[L.index("## Totals"):L.index("## Port order") + 25]))


def roots() -> None:
    """Every function not left out by name: the callees walk at depth 1 over them gives the call graph `build` uses."""
    keep = [f"0x{a:x}" for a, (_, dem) in load_sizes().items() if not left_out(dem)]
    ROOTS_FILE.write_text("\n".join(STEP_ROOTS + keep) + "\n")
    print(f"{len(keep) + len(STEP_ROOTS)} roots -> {ROOTS_FILE}")


def set_rows() -> None:
    """`set <edits.tsv> [class regex]`: each edit line `address<TAB>status<TAB>note` rewrites that row of ledger.tsv;
    then prints functions / bytes per status over the rows whose class matches the regex (default: every row)."""
    tsv = DOCS / "ida" / "ledger.tsv"
    lines = tsv.read_text().splitlines()
    edits = {}
    for ln in Path(sys.argv[2]).read_text().splitlines():
        if ln.strip():
            a, s, n = ln.split("\t", 2)
            assert s in STATUSES, ln
            edits[a] = (s, n)
    seen = set()
    for i, ln in enumerate(lines[1:], 1):
        r = ln.split("\t")
        if r[0] in edits:
            r[4], r[7] = edits[r[0]]
            lines[i] = "\t".join(r)
            seen.add(r[0])
    missing = sorted(set(edits) - seen)
    tsv.write_text("\n".join(lines) + "\n")
    cls = re.compile(sys.argv[3] if len(sys.argv) > 3 else ".")
    tot = {s: [0, 0] for s in STATUSES}
    for ln in lines[1:]:
        r = ln.split("\t")
        if cls.search(r[2]):
            tot[r[4]][0] += 1
            tot[r[4]][1] += int(r[1])
    print(f"{len(seen)} rows set; not found: {missing}")
    print("  ".join(f"{s} {n}/{b}" for s, (n, b) in tot.items()))


def todo() -> None:
    """`todo CLASS_REGEX [N]`: the rows of the matching classes per status (counts, bytes), then the N largest rows
    not yet verified / not-gameplay (address, size, class::method)."""
    rx, n = re.compile(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 40
    rows = [r.split("\t") for r in (DOCS / "ida" / "ledger.tsv").read_text().splitlines()[1:]]
    rows = [r for r in rows if rx.fullmatch(r[2])]
    for s in STATUSES:
        sel = [r for r in rows if r[4] == s]
        print(f"{s}: {len(sel)} / {sum(int(r[1]) for r in sel)}")
    left = sorted((r for r in rows if r[4] in ("modelled-unverified", "not-modelled")), key=lambda r: -int(r[1]))
    for r in left[:n]:
        print(f"{r[0]}\t{r[1]}\t{r[2]}::{r[3]}\t{r[4]}")


def mark() -> None:
    """`mark "ADDR|STATUS|NOTE" ...`: set the status and note of ledger rows by address (a port pass's result)."""
    tsv = DOCS / "ida" / "ledger.tsv"
    lines = tsv.read_text().splitlines()
    want = {a.lower(): (s, n) for a, s, n in (x.split("|", 2) for x in sys.argv[2:])}
    for i, ln in enumerate(lines[1:], 1):
        r = ln.split("\t")
        if r[0].lower() in want:
            r[4], r[7] = want.pop(r[0].lower())
            lines[i] = "\t".join(r)
    tsv.write_text("\n".join(lines) + "\n")
    if want:
        sys.exit(f"not in the ledger: {sorted(want)}")


if __name__ == "__main__":
    {"classes": classes, "roots": roots, "build": build, "todo": todo, "mark": mark, "set": set_rows}[sys.argv[1]]()
