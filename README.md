# Engineering Impact

**Who are the most impactful engineers in a codebase — and why?**

A metric and an interactive dashboard that rank contributors by the *impact* of
their work rather than the *volume* of it. Built and demonstrated on the
[PostHog](https://github.com/PostHog/posthog) repo (last 90 days), but it runs
on any git repository.

> **Live dashboard:** https://weave.data2dialog.ai

![dashboard](dashboard/preview.png)

---

## The thesis

> **Impact = Centrality × Survival**
>
> For each file a developer touched: *(how many of their lines survive)* ×
> *(how many other files depend on that file)*, summed across all their files.

Lines of code, commits, and PRs all measure the same thing wearing different
clothes: **motion**. They answer "how much did someone do," not "how much did it
matter." So instead of counting output, this scores two things that are hard to
fake and that each kill a different way to game the metric:

- **Centrality** — *does the code matter?* How deep in the system the change
  lives. Inspired by PageRank: a file matters if many files depend on it. A
  three-line fix to a core module should beat a thousand lines in a corner
  nobody imports. This kills **leaf-node spam**.
- **Survival** — *does the code last?* Code reverted or rewritten within days
  was wrong, premature, or noise; code still load-bearing 90 days later was
  real. This kills **churn**.

You have to write code that is both central *and* correct to rank.

## How it's computed

Everything comes from **local git history** — no GitHub API, no rate limits.
Anyone can clone the public repo and reproduce every number.

**Centrality — a one-time import-graph scan** (`pipeline.py`, phase B).
Parse every file's imports once to build a "who-depends-on-whom" graph, then
score each file by its **afferent coupling** (how many files import it) as a
**percentile**: top-decile ≈ 0.9, median ≈ 0.5, leaf ≈ 0.1. Percentile, not raw
counts — otherwise one hub file (PostHog's `types.ts`, imported ~2,500×) would
dominate the whole board.

**Survival — one `git blame` sweep at HEAD** (`pipeline.py`, phase D).
For every line still alive today, `git blame` says who wrote it. A line counts
only if HEAD still attributes it to that author's commit, so reverts, rewrites,
and churn fall to zero **automatically — no special-casing**. Judged at HEAD, so
very recent code is treated as *not yet tested*, not as failed. Only "meaningful"
lines count (imports, comments, blanks, and pure punctuation are excluded), so
adding an import to a central file earns nothing.

**Scoring — per file, then summed** (`build_dashboard.py`).

```
Impact(developer) = Σ over each file they touched of
                    (their surviving lines in it) × (that file's centrality)
```

The multiply happens **per file**, then sums — never one average centrality
times one total. Commits, PRs, and lines written are shown for context, never
in the score.

**Calibration from the data, not by feel.** Three weightings were compared
against the real 142-engineer distribution (`pipeline.py` prints all three):
*linear* let the one hub file dominate, *log* collapsed back toward raw volume,
**percentile** was the balance. The choice is shown, not asserted.

## Why I trust it (validation)

`validate_pr.py` runs the metric on a single commit. On real PostHog PRs it
behaves exactly as a human reviewer would expect:

| PR | what it is | result |
|---|---|---|
| `feat(conversations): create ticket` | a real, durable feature | **85% survival**, impact 303 |
| a reverted backfill PR | 692 lines, reverted | **1 line alive, 0% survival**, impact 1 |
| a 2,486-line HogQL refactor | deep core change | concentrated in **high-centrality** files |

```bash
python validate_pr.py /path/to/posthog <commit-sha>
```

## Findings — PostHog, last 90 days

142 contributors, ~7,600 commits. Top 5 by impact:

1. **Tom Owers** — 92k surviving lines across the `temporal` / `data_warehouse`
   core; a high-volume builder whose infra code lasts.
2. **Marius Andra** — the standout: the **highest centrality** on just 75
   commits. Surgical work in the most depended-upon code. Commit-counting would
   bury him; this surfaces him.
3. **Paul D'Ambra** — session-replay core, 33k durable lines.
4. **Matt Pua** — 32k surviving lines in central code.
5. **Andrew Maguire** — broad surviving footprint across the core.

That Marius (#2, 75 commits) outranks contributors with 3–6× the commits is the
metric earning its keep: it rewards load-bearing code, not motion.

## Run it yourself

Requires Python 3 (standard library only) and `git`. Point it at any local clone:

```bash
git clone https://github.com/PostHog/posthog        # the repo to analyze
python pipeline.py        ./posthog                 # ~minutes: centrality + blame sweep (cached)
python build_dashboard.py ./posthog                 # scoring -> dashboard/dashboard_data.js
open dashboard/index.html                           # the single-page dashboard
```

`pipeline.py` caches the expensive blame sweep in `cache/`; re-run scoring
instantly, or pass `--reblame` to redo it.

## Layout

```
pipeline.py            step 1 — import-graph centrality + git-blame survival -> cache/
build_dashboard.py     step 2 — percentile-weighted scoring -> dashboard/dashboard_data.js
validate_pr.py         sanity-check the metric on any single commit/PR
dashboard/
  index.html           single-page dashboard (vanilla JS + SVG, no build step)
  dashboard_data.js     pre-generated data, so the dashboard opens without rerunning
```

## Limitations (stated honestly, and on the dashboard)

- A git repo is a **partial** view of contribution — it can't see mentoring,
  design, the review comment that stopped an outage, or the architecture
  decision killed before it was written. This ranks the slice of impact a repo
  can see, and says so.
- Centrality is **file-level**, a proxy for function-level (chosen for
  robustness — naive symbol-name matching produced garbage like `name` = 9,615
  false dependents).
- Centrality is read at today's HEAD; `git blame` credits moved code to the
  mover; the 90-day window means very new code hasn't been fully time-tested.
- It's diagnostic, not a comp tool — attach stakes and you invite Goodhart.
