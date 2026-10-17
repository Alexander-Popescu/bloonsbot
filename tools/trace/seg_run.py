"""seg_run.py [t1|t2|both|t2@T] [extra diff args...] [ENV:K=V ...]: run the diff and print only the summary.

t1 / t2 are the two Sandbox validation traces; `t2@T` runs a segment (tools/trace/seg.py) from quiescent trace
tick T. Optional ignore patterns (one per line, '#' comments) are read from SEG_IGNORE (env) or, by default,
<repo>/scratch/ignore.txt if it exists.

Run: python3 -I tools/venv_run.py <repo> tools/trace/seg_run.py t2@28000"""
import subprocess, sys, os
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
T1 = "/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/btdb_20261017_001524_p99111_m1.btrace"
T2 = "/Users/alex/Documents/Programming Projects/bloonsBot/game_data/traces/validation/btdb_20261017_030424_wattle_resorts_Sandbox_m1.btrace"
which = sys.argv[1] if len(sys.argv) > 1 else 'both'
if '@' in which:  # t2@T: segment run (tools/trace/seg.py) from quiescent trace tick T
    which, seg_t = which.split('@')
    os.environ['SEG'] = seg_t
extra = [a for a in sys.argv[2:] if not a.startswith('ENV:')]
for a in sys.argv[2:]:  # ENV:K=V sets an environment variable for the run
    if a.startswith('ENV:'):
        k, _, v = a[4:].partition('=')
        os.environ[k] = v
NLINES = int(os.environ.get('NLINES', '30'))
IGN = []
ign_file = os.environ.get('SEG_IGNORE') or os.path.join(ROOT, 'scratch', 'ignore.txt')
if os.path.exists(ign_file):
    for l in open(ign_file):
        l = l.split('#')[0].strip()
        if l:
            IGN += ['--ignore', l]
for name, tr, args in (('t1', T1, ['--mode', 'Sandbox', '--ruleset', 'Sandbox']), ('t2', T2, IGN)):
    if which not in (name, 'both'):
        continue
    seg = os.environ.get('SEG')
    cmd = [sys.executable, os.path.join(ROOT, 'tools', 'trace', 'seg.py'), tr, seg] if seg else \
        [sys.executable, '-m', 'bloonsim.trace.diff', tr]
    p = subprocess.run(cmd + ['--pos-tol', '0.01', '--show', '6'] + args + extra,
                       capture_output=True, text=True, cwd=ROOT)
    out = p.stdout.splitlines()
    keep = [l for l in out if not l.startswith('note:')]
    notes = [l for l in out if l.startswith('note:') and ('late' in l or 'reject' in l.lower())]
    print(f'== {name}:', *keep[:NLINES], sep='\n')
    if notes:
        print(f'  ({len(notes)} late/reject notes; first: {notes[0][:200]})')
    if p.stderr.strip():
        print('STDERR', p.stderr[-1500:])
