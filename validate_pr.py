#!/usr/bin/env python3
"""
Sanity-check the metric on a single commit / squash-merged PR.

For one commit it shows, per file: how many of the commit's lines are still
alive at HEAD (survival) and how central that file is (importers / percentile),
then the impact contribution = surviving lines x centrality. This is the unit
the whole metric is built from, and it's how the metric was validated:

    a reverted PR   -> ~0% survival           (no credit, automatically)
    a core refactor -> high centrality files  (high impact per line)
    a leaf feature  -> low centrality          (survives, but low impact)

Run pipeline.py first (it builds cache/popularity.json).

Usage:
    python validate_pr.py /path/to/repo <commit-sha>
"""
import subprocess, os, sys, json, bisect

ROOT = os.path.abspath(sys.argv[1]); SHA = sys.argv[2]
HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
pop = json.load(open(f"{HERE}/cache/popularity.json"))
allvals = sorted(pop.values())
def weight(f):
    p = pop.get(f, 0)
    return 0.10 if p == 0 else bisect.bisect_right(allvals, p) / len(allvals) + 0.10
def run(*a): return subprocess.run(["git", *a], capture_output=True, text=True).stdout
def sig(p):
    if '/generated/' in p: return False
    if p.endswith(('.schemas.ts','.zod.ts','.ambr','.snap','.lock','.svg','.png','.json','.md','.txt','.yaml','.yml')): return False
    if '__snapshots__' in p: return False
    return (p.rsplit('.',1)[-1] if '.' in p else '') in {'py','ts','tsx','js','jsx','rs','go','sql','scss','css','hog'}

full = run("rev-parse", SHA).strip()
subj = run("show", "-s", "--format=%s  (%an, %cd)", "--date=short", full).strip()
print(f"\n{subj}\n{'-'*72}")
print(f"{'file':44}{'added':>7}{'alive':>7}{'surv%':>7}{'central':>9}{'impact':>8}")

tot_add = tot_alive = tot_impact = 0.0
for line in run("show", "--numstat", "--format=", full).splitlines():
    p = line.split("\t")
    if len(p) != 3 or p[0] == "-" or not sig(p[2]): continue
    f, added = p[2], int(p[0])
    alive = 0
    if os.path.exists(f):
        alive = sum(1 for ln in run("blame","-w","-l","HEAD","--",f).splitlines()
                    if ln[:41].lstrip('^')[:40] == full)
    contrib = alive * weight(f)
    tot_add += added; tot_alive += alive; tot_impact += contrib
    print(f"{f.split('/',99)[-1][-44:]:44}{added:>7}{alive:>7}{(alive/added if added else 0):>6.0%}{pop.get(f,0):>9}{contrib:>8.0f}")

print('-'*72)
print(f"{'TOTAL':44}{tot_add:>7.0f}{tot_alive:>7.0f}{(tot_alive/tot_add if tot_add else 0):>6.0%}{'':>9}{tot_impact:>8.0f}")
print(f"\nimpact contribution of this PR = {tot_impact:.0f}  "
      f"(surviving lines x file centrality, summed per file)")
