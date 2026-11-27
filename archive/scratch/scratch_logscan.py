"""scratch_logscan.py FILE REGEX [MAXLEN] [MAXHITS]: line:text of every line matching REGEX (gz ok), then the hit count."""
import gzip
import re
import sys

p, rx = sys.argv[1], re.compile(sys.argv[2])
n = int(sys.argv[3]) if len(sys.argv) > 3 else 300
m = int(sys.argv[4]) if len(sys.argv) > 4 else 200
f = gzip.open(p, "rt", errors="replace") if p.endswith(".gz") else open(p, errors="replace")
hits = 0
for i, s in enumerate(f, 1):
    h = rx.search(s)
    if h:
        hits += 1
        if hits <= m:
            print(f"{i}: {(h.group('o') if 'o' in rx.groupindex else s.rstrip())[:n]}")
print("hits", hits)
