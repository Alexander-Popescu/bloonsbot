"""volleys.py A B: real aircraft volleys (tick, n, mean origin) in A..B, plus bloon count at those ticks."""
import os, sys, importlib.util
TR = "/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
spec = importlib.util.spec_from_file_location('airpin', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'airpin.py'))
ap = importlib.util.module_from_spec(spec); spec.loader.exec_module(ap)
A, B = int(sys.argv[1]), int(sys.argv[2])
p = ap.AirPin(TR, A)
prev = None
for t in p.ticks:
    if A <= t <= B:
        v = p.volley[t]
        m = p._mean(v)
        print(t, '' if prev is None else f'+{t - prev}', len(v), f'{m[0] + 256:.3f},{m[1]:.3f}')
        prev = t
