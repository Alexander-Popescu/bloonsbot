"""seg.py TRACE T [diff args]: segment.py (hub tool) + rebuild of the real field's live projectiles at T.

Step the sim without comparing up to trace tick T, wipe the sim's slot-1 field to match the real frame
(towers at the same spot kept, bloons rebuilt), and rebuild each live real projectile from a sim projectile of the
same owner tower type/upgrades (deepcopy of the last one the sim had; position / elapsed / pierce from the real
frame). Then compare from T on and report the first divergence (like bloonsim.trace.diff).
Env: STOPAT=tick (stop comparing after it), DUMP=1 (print sim projectiles at T), PIN_AIR=0 (no airpin.py),
SEG_EXTRA_ACTIONS=path (extra timed inputs, default <repo>/scratch/seg_extra_actions.json if present).

Run from the repo root: python3 -I tools/venv_run.py <repo> tools/trace/seg.py TRACE T [diff args]
(or through tools/trace/seg_run.py)."""
import copy
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path[0] = ROOT  # the repo root, not this directory
import bloonsim.trace.diff as D
from bloonsim.trace.view import canonical, compare, Names

trace, T = sys.argv[1], int(sys.argv[2])
PROBE = None  # env PROBE="A:B:regex" (prefix regex with '=' to print equal values too): print instead of stopping
if os.environ.get('PROBE'):
    import re
    _a, _b, _rx = os.environ['PROBE'].split(':', 2)
    PROBE = (int(_a), int(_b), re.compile(_rx.lstrip('=')), _rx.startswith('='))


def flat(v, p, out):
    if isinstance(v, dict):
        for k, x in v.items():
            flat(x, f'{p}.{k}' if p else str(k), out)
    elif isinstance(v, (list, tuple)) and v and isinstance(v[0], (dict, list, tuple)):
        for i, x in enumerate(v):
            flat(x, f'{p}[{i}]', out)
    else:
        out[p] = v
    return out


STATE = {'ms': None}
if os.environ.get('HOOKDMG'):  # HOOKDMG="A:B": print apply_damage calls during sim ticks A..B (with callers)
    import traceback
    import bloonsim.engine.damage as DM
    _ha, _hb = (int(x) for x in os.environ['HOOKDMG'].split(':'))
    _orig = DM.apply_damage

    def _hooked(side, gd, ctx, row, amount, *a, **k):
        ms = STATE['ms']
        if ms is not None and _ha <= ms.tick <= _hb:
            from bloonsim.engine.bloons import tables
            st = traceback.extract_stack(limit=6)[:-1]
            print(f'sim tick {ms.tick}: dmg {amount} {a} {k} on {int(side.bloons.id[row])} '
                  f'{tables(gd).order[int(side.bloons.type_idx[row])]} h={float(side.bloons.health[row])} <- '
                  + ' < '.join(f'{os.path.basename(f.filename)}:{f.lineno}:{f.name}' for f in reversed(st[-4:])))
        return _orig(side, gd, ctx, row, amount, *a, **k)

    DM.apply_damage = _hooked
    for _m in list(sys.modules.values()):
        if getattr(_m, '__name__', '').startswith('bloonsim') and getattr(_m, 'apply_damage', None) is _orig:
            _m.apply_damage = _hooked

PRINTED = []
PIN = None
if os.environ.get('PIN_AIR', '1') == '1':  # pin FollowPlayer aircraft to the real volley origins (cursor = input)
    import importlib.util
    _spec = importlib.util.spec_from_file_location('airpin', os.path.join(HERE, 'airpin.py'))
    airpin = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(airpin)
    PIN = airpin.AirPin(trace, T)
DUMPAIR = tuple(int(x) for x in os.environ['DUMPAIR'].split(':')) if os.environ.get('DUMPAIR') else None
DUMPKINDS = os.environ.get('DUMPKINDS', 'aircraft').split(',')
REAL_TYPES = {}  # real tower id -> (type flag, ul0, ul1)
TEMPLATES = {}  # (sim type name, ul0, ul1) -> deepcopy of a sim projectile


def owner_key(side, p):
    t = side.towers.get(getattr(p, 'owner_tower', 0))
    if t is None:
        return None
    ul0 = sum(1 for x in t.upgrade_seq if x == 0)
    return (t.type_name, ul0, len(t.upgrade_seq) - ul0)


def collect_templates(side):
    for k in side.tasks.values():
        if getattr(k, 'kind', '') == 'projectile' and k.alive and k.elapsed > 1.5:
            key = owner_key(side, k)  # newest fired (current upgrades) wins
            if key is not None and (key not in TEMPLATES or TEMPLATES[key][0] != side_tick(side) or
                                    k.elapsed < TEMPLATES[key][1].elapsed):
                TEMPLATES[key] = (side_tick(side), copy.deepcopy(k))


def side_tick(side):
    return STATE['ms'].tick


def wipe(ms, slot, real_fr=None, gd=None, names=None):
    """Clear bloons / tasks; keep the sim towers that sit where a live real tower is (same x/y within 0.01)."""
    from bloonsim.engine.state import BloonTable
    side = ms.sides[slot]
    collect_templates(side)
    keep = set()
    if real_fr is not None:
        pts = [(t['x'], t['y']) for t in real_fr.towers if not t['removed']]
        for tid, st in side.towers.items():
            wx = st.x + (256.0 if side.map_side == 'right' else 16.0)
            if any(abs(wx - x) < 0.01 and abs(st.y - y) < 0.01 for x, y in pts):
                keep.add(tid)
    for tid in [k for k in side.towers if k not in keep]:
        del side.towers[tid]
    side.tasks.clear()
    side.pending_tasks.clear()
    side.homing.clear()
    side.bloons = BloonTable()
    ox = 256.0 if side.map_side == 'right' else 16.0
    if real_fr is not None and gd is not None:
        # rebuild the real field's live bloons (no statuses): type, route, distance, health, position
        from bloonsim.engine.bloons import tables
        from bloonsim.trace.view import bloon_name
        tb = tables(gd)
        for b in real_fr.bloons:
            if b['removed']:
                continue
            ti = tb.index[bloon_name(b['type'])]
            side.bloons.append(id=ms.ids.new(), alive=True, type_idx=ti, spawned_type_idx=ti, health=b['health'],
                               max_health=b['max_health'], route=int(b['path_index']), distance=b['distance'],
                               x=b['x'] - ox, y=b['y'], sent=True, spawn_round=side.round.round)
            if b['n_status']:
                print('warning: rebuilt bloon had statuses', b['status_mask'])
        idmap = {b['id']: int(side.bloons.id[i]) for i, b in enumerate([b for b in real_fr.bloons if not b['removed']])}
        from bloonsim.engine.towers import WeaponPhase
        for tid in keep:  # weapon state and RNG from the real tower at the same spot
            st = side.towers[tid]
            wx = st.x + ox
            rt = next(t for t in real_fr.towers if not t['removed'] and abs(t['x'] - wx) < 0.01 and abs(t['y'] - st.y) < 0.01)
            st.rng_state = int(rt['rng'])
            for rw in rt['weapons']:
                s = int(rw['slot'])
                if s < len(st.weapons) and st.weapons[s] is not None:
                    w = st.weapons[s]
                    w.phase = WeaponPhase(int(rw['state']))
                    w.timer = float(rw['timer'])
                    w.shots_this_round = int(rw['shots'])
                    w.target = idmap.get(rw['target_id']) if rw['target_id'] else None
    if real_fr is not None:
        for k in real_fr.tasks:
            if k['dead']:
                continue
            if not k['is_projectile']:
                print('warning: live real non-projectile task not rebuilt', dict(k))
                continue
            ty, u0, u1 = REAL_TYPES.get(k['owner_tower_id'], (None, 0, 0))
            key = (names.tower(ty) if ty is not None else None, u0, u1)
            tpl = TEMPLATES.get(key)
            if tpl is None:
                print('warning: no sim template for', key, 'templates', list(TEMPLATES))
                continue
            if k['hits'] or k['target_id']:
                print('warning: rebuilt projectile had hits/target', dict(k))
            p = copy.deepcopy(tpl[1])
            if not PRINTED:
                print('template', tpl[0], p.task_ref, p.elapsed, p.private.get('dmg_types'))
                PRINTED.append(1)
            p.id = ms.ids.new()
            p.private.pop('hid', None)
            p.x, p.y, p.prev_x, p.prev_y = k['x'] - ox, k['y'], k['px'] - ox, k['py']
            p.elapsed = float(k['elapsed'])
            p.pierce_left = int(k['pierce'])
            p.hit_moabs = []
            p.alive = True
            p.target_bloon = None
            side.tasks[p.id] = p
            print(f'rebuilt projectile {k["id"]} ({key}) at {k["x"]:.3f},{k["y"]:.3f} elapsed {k["elapsed"]:.3f}')
    side.round.natural_alive = 0


def run_diff(frames, names, gd, config, actions, *, tower_ref, offset, tol, ignore, sync_rng, max_ticks, xform,
             notes, sim_xform):
    from bloonsim.engine.phases import Phase
    from bloonsim.trace.sim_export import SimExporter, sim_frames
    match, rr = D._new_match(config, gd, tower_ref)
    ms = match.state
    STATE['ms'] = ms
    ex = SimExporter(gd, dead=match.phase_overrides[Phase.CLEAN_TARGETS])
    rep = D.DiffReport(diverged=False, offset=offset, notes=list(notes))
    extra = os.environ.get('SEG_EXTRA_ACTIONS') or os.path.join(ROOT, 'scratch', 'seg_extra_actions.json')
    if os.path.exists(extra):  # hub workaround inputs not yet derived: [[tick, player, "Type", {args}], ...]
        import json
        from bloonsim.match import actions as A
        from bloonsim.trace.inputs import TimedAction
        for tk, pl, ty, args in json.load(open(extra)):
            actions = list(actions) + [TimedAction(int(tk), int(pl), getattr(A, ty)(**args))]
    queue = sorted(actions, key=lambda a: a.tick)
    qi = 0
    seen = [set(), set()]
    wiped = False
    stopat = int(os.environ.get('STOPAT', '0')) or None
    for t, by_slot in D.group_ticks(frames):
        target = t - offset + 1
        if target < 1:
            continue
        if max_ticks is not None and target > max_ticks:
            break
        if stopat is not None and t > stopat:
            break
        while ms.tick < target and ms.result is None:
            while qi < len(queue) and queue[qi].tick <= ms.tick:
                match.submit(queue[qi].player, [queue[qi].action], at_tick=ms.tick)
                qi += 1
            if wiped and PIN is not None:
                PIN.before_step(match, gd, ms.tick + offset)  # the step about to run makes real frame ms.tick+offset
            match.step()
            if wiped and PIN is not None:
                PIN.after_step()
        if 1 in by_slot:
            for tw in by_slot[1].towers:
                if not tw['removed']:
                    REAL_TYPES[tw['id']] = (tw['type'], tw['ul0'], tw['ul1'])
        if not wiped and t >= T - 600 and t % 30 == 0:
            collect_templates(ms.sides[1])
        if not wiped and t >= T:  # the sim now stands at the end of tick t, like the real frame
            wipe(ms, 1, by_slot.get(1), gd if os.environ.get('RECON', '1') == '1' else None, names())
            wiped = True
        nm = names()
        for s, fr in by_slot.items():
            real_towers = [tw for tw in fr.towers if not tw["removed"]]
            for i, st in enumerate(ms.sides[s].towers.values()):
                if st.id in seen[s]:
                    continue
                seen[s].add(st.id)
                if i < len(real_towers) and nm.tower(real_towers[i]["type"]) == st.type_name:
                    st.rng_state = int(real_towers[i]["rng"])
        if t <= T:
            continue
        sims = {fr.slot: fr for fr in sim_frames(ex, ms, tuple(sorted(by_slot)))}
        simnames = Names(ex.tower_names, ex.power_names, 0, 1)
        rep.last_tick = t
        if DUMPAIR and DUMPAIR[0] <= t <= DUMPAIR[1]:
            for a in ms.sides[1].towers.values():
                if getattr(a, 'kind', 'tower') in DUMPKINDS:
                    ws = [(w.slot, int(w.phase), round(w.timer, 4), w.target) for w in a.weapons if w is not None]
                    print(f't{t} {a.kind} {a.id} {a.type_name} x={a.x + 256:.4f} y={a.y:.4f} '
                          f'rot={getattr(a, "rotation", None)} rng={a.rng_state} w={ws} '
                          f'{ {k: v for k, v in (getattr(a, "flags", {}) or {}).items() if k.startswith("air")} }')
        if PROBE:
            pa, pb, rx, show_all = PROBE
            if t > pb:
                break
            if t >= pa and 1 in by_slot:
                r = flat(canonical(by_slot[1], nm, xform), '', {})
                s_ = flat(canonical(sims[1], simnames, sim_xform), '', {})
                for k in sorted(set(r) | set(s_)):
                    if rx.search(k):
                        rv, sv = r.get(k, '<none>'), s_.get(k, '<none>')
                        if show_all or rv != sv:
                            print(f't{t} {k}: real={rv} sim={sv}')
            continue
        for s in sorted(by_slot):
            diffs = list(compare(canonical(by_slot[s], nm, xform), canonical(sims[s], simnames, sim_xform), tol=tol,
                                 ignore=ignore))
            rep.frames_compared += 1
            if diffs:
                rep.diverged, rep.tick, rep.sim_tick, rep.slot, rep.differences = True, t, ms.tick, s, diffs
                break
        if rep.diverged:
            break
    return rep


D.run_diff = run_diff
sys.exit(D.main([trace] + sys.argv[3:]))
