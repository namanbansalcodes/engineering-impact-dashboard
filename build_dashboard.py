#!/usr/bin/env python3
"""
Engineering Impact — step 2 of 2 (scoring + dashboard data).

Reads the caches produced by pipeline.py and computes the final metric:

    Impact(developer) = sum over each file they touched of
                        (their surviving lines in it) x (that file's centrality)

Centrality is the percentile rank of a file's afferent coupling (how many files
import it): top-decile ~= 0.9, median ~= 0.5, leaf ~= 0.1 — bounded so no single
hub file can dominate. The multiply happens per file, then sums (never one
average times one total).

Emits dashboard/dashboard_data.js for the single-page dashboard.

Usage:
    python build_dashboard.py /path/to/repo   # same repo passed to pipeline.py
"""
import json, subprocess, re, bisect, os, sys
from collections import defaultdict

ROOT = next((a for a in sys.argv[1:] if not a.startswith("-")), os.environ.get("REPO", "."))
ROOT = os.path.abspath(ROOT)
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
os.chdir(ROOT)

pop  = json.load(open(f"{CACHE}/popularity.json"))
surv = json.load(open(f"{CACHE}/survivors.json"))
meta = json.load(open(f"{CACHE}/meta.json"))

# --- centrality weight: percentile rank of afferent coupling, leaf -> 0.1 floor
allvals = sorted(pop.values())
def weight(f):
    p = pop.get(f, 0)
    return 0.10 if p == 0 else bisect.bisect_right(allvals, p) / len(allvals) + 0.10

def gitout(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True).stdout

# --- pull-request count per author (distinct #NNNNN in squash-merge subjects)
BOT = re.compile(r'dependabot|github-actions|renovate|\[bot\]|posthog-bot|snyk|step-security|sentry-io|semantic-release|noreply@github', re.I)
prs = defaultdict(set)
for line in gitout("log","--since=90 days ago","--no-merges","--pretty=%ae|%an|%s").splitlines():
    try: ae, an, subj = line.split("|", 2)
    except ValueError: continue
    if BOT.search(ae) or BOT.search(an): continue
    for m in re.findall(r'#(\d{3,7})', subj): prs[an.strip().lower()].add(m)

def area(f):
    p = f.split('/')
    if p[0] in ('products','posthog','rust','frontend','ee','common','packages') and len(p) > 1:
        return f"{p[0]}/{p[1]}"
    return p[0]

rows = []
for ident, fs in surv.items():
    s = sum(fs.values())
    if s < 50: continue                       # drop trivially-small contributors
    impact = sum(c * weight(f) for f, c in fs.items())
    m = meta.get(ident, {})
    top = sorted(fs.items(), key=lambda kv: -kv[1] * weight(kv[0]))[:25]
    topfiles = [{"file": f, "short": "/".join(f.split('/')[-2:]), "area": area(f),
                 "lines": c, "dep": pop.get(f, 0), "contrib": round(c * weight(f))} for f, c in top]
    areas = defaultdict(int)
    for f, c in fs.items(): areas[area(f)] += c
    rows.append({"id": ident, "name": m.get("name", ident), "impact": round(impact),
                 "surv": s, "centrality": round(impact / s, 3) if s else 0,
                 "added": m.get("added", 0), "commits": m.get("commits", 0),
                 "prs": len(prs.get(ident, [])),
                 "rate": round(s / m["added"], 3) if m.get("added") else 0,
                 "areas": sorted(areas.items(), key=lambda kv: -kv[1])[:6],
                 "topfiles": topfiles})
rows.sort(key=lambda r: -r["impact"])
for i, r in enumerate(rows, 1): r["rank"] = i

# --- window / HEAD derived from the repo (not hardcoded)
head_short = gitout("rev-parse", "--short", "HEAD").strip()
head_date  = gitout("log", "-1", "--format=%cd", "--date=short").strip()
window_dates = gitout("log", "--since=90 days ago", "--format=%cd", "--date=short").splitlines()
start_date = window_dates[-1] if window_dates else ""

out = {"rows": rows,
       "meta": {"contributors": len(rows),
                "total_commits": sum(r["commits"] for r in rows),
                "window": f"{start_date} → {head_date} (90 days)",
                "head": head_short,
                "maxdep": max(allvals) if allvals else 0,
                "files_analyzed": len(pop)}}

os.makedirs(os.path.join(HERE, "dashboard"), exist_ok=True)
open(os.path.join(HERE, "dashboard", "dashboard_data.js"), "w").write("window.DATA=" + json.dumps(out) + ";")
print(f"wrote dashboard/dashboard_data.js  ({len(rows)} contributors)")
print("TOP 5:", [(r["rank"], r["name"], r["impact"]) for r in rows[:5]])
