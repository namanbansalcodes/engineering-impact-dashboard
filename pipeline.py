#!/usr/bin/env python3
"""
Engineering Impact — step 1 of 2 (the heavy git analysis).

For the last 90 days of any git repo, this computes the two raw signals the
metric is built from, attributing them to every human contributor at once:

  CENTRALITY  - a reverse import-graph: for every source file, how many other
                files import it (afferent coupling). PageRank intuition applied
                to files. Written to cache/popularity.json.

  SURVIVAL    - a single `git blame` sweep at HEAD: for every line still alive
                today, who wrote it. Reverts/rewrites/churn simply don't appear.
                Written to cache/survivors.json.

It also records per-author context (lines written, commits) in cache/meta.json.

100% local git — no GitHub API, no rate limits, fully reproducible.

Usage:
    python pipeline.py /path/to/repo            # run the analysis
    python pipeline.py /path/to/repo --reblame  # force-redo the blame sweep
"""
import subprocess, re, os, json, sys
from multiprocessing.pool import ThreadPool
from collections import defaultdict

ROOT = next((a for a in sys.argv[1:] if not a.startswith("-")), os.environ.get("REPO", "."))
ROOT = os.path.abspath(ROOT)
os.chdir(ROOT)
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
os.makedirs(CACHE, exist_ok=True)
WINDOW = "90 days ago"

SHA40 = re.compile(r'^([0-9a-f]{40}) ')
BOT = re.compile(r'dependabot|github-actions|renovate|\[bot\]|posthog-bot|snyk|step-security|sentry-io|semantic-release|noreply@github', re.I)

# A "significant" file = real source code. Excludes generated code, lockfiles,
# snapshots, fixtures, images, docs — the noise that would distort survival.
def sig(p):
    if '/generated/' in p: return False
    if p.endswith(('.schemas.ts','.zod.ts','.ambr','.snap','.lock','.svg','.png','.json','.md','.txt','.yaml','.yml')): return False
    if '__snapshots__' in p or p.endswith('lock.yaml'): return False
    e = p.rsplit('.', 1)[-1] if '.' in p else ''
    return e in {'py','ts','tsx','js','jsx','rs','go','sql','scss','css','hog'}

def run(args):
    return subprocess.run(args, capture_output=True, text=True).stdout

# A "meaningful" surviving line = not an import / comment / blank / pure punctuation.
# Keeps the survival count about real logic, and means adding an import to a
# central file earns ~nothing.
def meaningful(s):
    s = s.strip()
    if not s: return False
    if s.startswith('import ') or (s.startswith('from ') and ' import' in s): return False
    if s.startswith(('#','//','/*','*','*/','"""',"'''",'<!--')): return False
    if len(s) <= 2: return False
    if all(c in '(){}[];,:.' for c in s): return False
    return True

# ---------- PHASE A: file universe at HEAD ----------
print("Phase A: file universe...", flush=True)
allfiles = [f for f in run(["git","ls-files"]).splitlines() if sig(f)]
pyfiles  = [f for f in allfiles if f.endswith('.py')]
tsfiles  = set(f for f in allfiles if f.endswith(('.ts','.tsx','.js','.jsx')))
print(f"  {len(allfiles)} significant files ({len(pyfiles)} py, {len(tsfiles)} ts/js)", flush=True)

# ---------- PHASE B: CENTRALITY (reverse-import index) ----------
# Parse every import statement once; tally, per file, the distinct files that
# import it. Collision-free (real import edges, not bare name grep).
print("Phase B: centrality (import graph)...", flush=True)
mod2file = {}
for f in pyfiles:
    m = f[:-3].replace('/', '.')
    if m.endswith('.__init__'): m = m[:-9]
    mod2file[m] = f
pop = defaultdict(set)  # target file -> set of importer files

for line in run(["git","grep","-nI","-E",r"^[[:space:]]*(from |import )","--","*.py"]).splitlines():
    try: importer, _, content = line.split(":", 2)
    except ValueError: continue
    content = content.strip()
    m = re.match(r'from\s+([\w.]+)\s+import\s+(.*)', content)
    if m:
        base, rest = m.group(1), m.group(2)
        names = [n.strip().split(' as ')[0] for n in rest.replace('(','').replace(')','').split(',') if n.strip() and n.strip() != '*']
        hit = False
        for n in names:
            cand = base + '.' + n
            if cand in mod2file: pop[mod2file[cand]].add(importer); hit = True
        if not hit and base in mod2file: pop[mod2file[base]].add(importer)
        continue
    m = re.match(r'import\s+([\w.]+)', content)
    if m and m.group(1) in mod2file: pop[mod2file[m.group(1)]].add(importer)

# TS/JS: resolve `from '<spec>'` (relative + a few common path aliases) to a file.
ALIAS = [('lib/','frontend/src/lib/'),('scenes/','frontend/src/scenes/'),('~/','frontend/src/'),
         ('products/','products/'),('@common/','common/'),('storybook/','.storybook/')]
def resolve_ts(importer, spec):
    if spec.startswith('.'):
        base = os.path.normpath(os.path.join(os.path.dirname(importer), spec))
    else:
        base = None
        for a, r in ALIAS:
            if spec.startswith(a): base = r + spec[len(a):]; break
        if base is None: return None
    for ext in ('.ts','.tsx','.js','.jsx','/index.ts','/index.tsx','/index.js','/index.jsx'):
        if base + ext in tsfiles: return base + ext
    return base if base in tsfiles else None

for line in run(["git","grep","-nI","-E",r"from ['\"]","--","*.ts","*.tsx","*.js","*.jsx"]).splitlines():
    try: importer, _, content = line.split(":", 2)
    except ValueError: continue
    m = re.search(r"from ['\"]([^'\"]+)['\"]", content)
    if not m: continue
    t = resolve_ts(importer, m.group(1))
    if t and t != importer: pop[t].add(importer)

popularity = {f: len(s) for f, s in pop.items()}
json.dump(popularity, open(f"{CACHE}/popularity.json", "w"))
vals = sorted(popularity.values())
pctl = lambda p: vals[min(len(vals)-1, int(len(vals)*p/100))] if vals else 0
print(f"  files with >=1 importer: {len(vals)}  | p50={pctl(50)} p90={pctl(90)} p99={pctl(99)} max={vals[-1] if vals else 0}", flush=True)
print("  most-imported files:", [(f.split('/')[-1], n) for f, n in sorted(popularity.items(), key=lambda x:-x[1])[:8]], flush=True)

# ---------- PHASE C: window commits (humans only) ----------
print("Phase C: window commits...", flush=True)
out = run(["git","log",f"--since={WINDOW}","--no-merges","--pretty=__C__%H|%ae|%an|%ct","--numstat"])
sha_id={}; ident_name={}; added=defaultdict(int); commits=defaultdict(int); targets=set(); skip=False; curid=None
for line in out.splitlines():
    if line.startswith("__C__"):
        h, ae, an, ct = line[5:].split("|")
        if BOT.search(ae) or BOT.search(an): skip = True; continue
        skip = False; curid = an.strip().lower()
        sha_id[h] = curid; ident_name[curid] = an.strip(); commits[curid] += 1
        continue
    if skip: continue
    p = line.split("\t")
    if len(p) == 3 and p[0] != "-" and sig(p[2]):
        added[curid] += int(p[0])
        if os.path.exists(p[2]): targets.add(p[2])
human_sha = set(sha_id)
print(f"  {len(set(sha_id.values()))} human contributors | {len(human_sha)} commits | {len(targets)} files to blame", flush=True)

# ---------- PHASE D: SURVIVAL (one blame sweep, cached) ----------
BLAME = f"{CACHE}/survivors.json"
if os.path.exists(BLAME) and "--reblame" not in sys.argv:
    survivors = json.load(open(BLAME))
    print("Phase D: loaded blame cache (pass --reblame to redo)", flush=True)
else:
    print(f"Phase D: blaming {len(targets)} files at HEAD...", flush=True)
    def blame(f):
        local = defaultdict(lambda: defaultdict(int))
        cur = None
        for ln in run(["git","blame","-w","--porcelain","HEAD","--",f]).split("\n"):
            m = SHA40.match(ln)
            if m: cur = m.group(1)
            elif ln.startswith("\t") and cur in human_sha and meaningful(ln[1:]):
                local[sha_id[cur]][f] += 1
        return local
    survivors = defaultdict(lambda: defaultdict(int)); done = [0]; tl = sorted(targets)
    with ThreadPool(32) as pool:
        for loc in pool.imap_unordered(blame, tl, chunksize=8):
            for ident, fs in loc.items():
                for f, c in fs.items(): survivors[ident][f] += c
            done[0] += 1
            if done[0] % 2000 == 0: print(f"    {done[0]}/{len(tl)}", flush=True)
    survivors = {k: dict(v) for k, v in survivors.items()}
    json.dump(survivors, open(BLAME, "w"))
    print("  blame done, cached", flush=True)

# per-author context (transform-independent)
meta = {ident: {"name": ident_name.get(ident, ident),
                "added": added.get(ident, 0),
                "commits": commits.get(ident, 0),
                "surv": sum(fs.values())}
        for ident, fs in survivors.items()}
json.dump(meta, open(f"{CACHE}/meta.json", "w"))

# ---------- PHASE E: scoring + weighting calibration ----------
# Impact = sum over an author's surviving lines of the centrality-weight of the
# file each line lives in. Three weightings are compared so the choice is shown
# to be data-driven, not arbitrary:
#   linear  -> one mega-imported hub file dominates the whole board
#   log     -> centrality flattens; collapses back toward raw line count
#   percentile (CHOSEN) -> bounded, robust; centrality matters without one file ruling
import bisect, math
def percentile_weight(p):
    if p == 0: return 0.10
    return bisect.bisect_right(vals, p) / len(vals) + 0.10
transforms = {"percentile": percentile_weight,
              "log": lambda p: math.log1p(p) + 1,
              "linear": lambda p: p + 1}
print("\nPhase E: scoring (top 10 by each weighting)...", flush=True)
for name, tf in transforms.items():
    scored = sorted(((sum(c*tf(popularity.get(f,0)) for f,c in fs.items()), meta[i]["name"], meta[i]["surv"])
                     for i, fs in survivors.items() if meta[i]["surv"] >= 50), reverse=True)
    tag = "  <- CHOSEN" if name == "percentile" else ""
    print(f"\n  === {name}{tag} ===")
    for rank, (imp, nm, surv) in enumerate(scored[:10], 1):
        print(f"  {rank:>2} {nm[:24]:24} impact={imp:>10.0f}  surviving_lines={surv}")
print("\nDONE. Now run:  python build_dashboard.py", flush=True)
