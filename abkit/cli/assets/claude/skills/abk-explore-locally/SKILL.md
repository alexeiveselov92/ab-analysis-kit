---
name: abk-explore-locally
description: >-
  Break an A/B experiment down in ways nobody pre-registered — by platform,
  country, a cohort — on this machine, with the team's own method, via `abk
  export` or the SQL `get_unit_query` returns, then `abkit.local.compare_file` /
  `compare_segments` (or the MCP tools `query_file_comparison` /
  `query_file_segments`). Use when the user asks "how did it do on iOS?", "split
  this by country", "what about new users only?", or wants to recompute an
  experiment's comparison from a per-unit file. Every number it produces is
  EXPLORATORY and must never be reported as the experiment's verdict.
---

# Explore an experiment locally (exploratory, never a decision)

The confirmatory answer to "did it work?" is the experiment's **readout** —
`get_readout`, the HTML report, the dashboard. This skill is for everything
else: a breakdown nobody declared before the experiment started. It computes
with the **team's method** (the pipeline's own code, not a test you write), on
this machine, from a per-unit file, and every result says so in fields:
`exploratory: true`, `decision_valid: false`.

Full guide: the docs' **Exploring locally** page;
`.claude/rules/ab-analysis-kit/cli.md` has the commands.

## Hard rules — read before producing any number

1. **Never present an exploratory result as the verdict.** Do not write "the
   experiment won on iOS" or "ship it for new users". Write "exploratory, not
   corrected for multiplicity: on iOS the effect was … (CI …)". If the user wants
   a decision, point them at the readout.
2. **Many segments ⇒ some look significant by chance.** With 20 segments at
   α = 0.05, about one is "significant" on pure noise. Say so whenever you show
   more than a couple of segments, and never cherry-pick the one that "won".
3. **Never write your own test.** Use `compare_file` / `compare_segments` (or the
   `query_file_*` tools). They run the pipeline's code with the team's settings;
   a hand-rolled t-test on the same file is a different number.
4. **The sequential (always-valid) mode is refused** locally — say so rather
   than reaching for a fixed interval as a substitute.

## Step 1 — Get a per-unit file

Pick ONE route:

- **The analyst has warehouse access in this project** →
  ```bash
  abk export --select <experiment> --metric <metric> --out units.csv
  ```
  (`--at '<UTC cutoff>'` for an earlier look; the default is the latest computed
  one). It writes `units.csv` plus `units.csv.abk.json` (the sidecar: settings,
  cutoff) and says whether the file is **certified** — i.e. still reproduces the
  persisted row.
- **Only the abkit server is reachable** → call `get_unit_query(name=<experiment>,
  metric=<metric>)` (the server must run with `--expose-sql`). Run its
  `metric_sql` with the user's own warehouse tool and save the result as a CSV;
  save the reply's `sidecar` next to it as `<file>.abk.json`. If `preperiod_sql`
  is present (a CUPED pre-period), run it too and save it as a second file — it
  is passed as `covariate_file`. If the reply has a `stratum_note`, a CSV is
  refused until you pass `stratum_type` — the stratum column's type in the
  warehouse (`int` for an integer segment id); do not guess `str` for numbers.
  Or save the result as Parquet, which keeps the type.

## Step 2 — Add the attribute to split by

The file carries the unit key, the arm, the metric columns, the covariate and
the stratum — nothing else. To split by platform, country, …, **join that
attribute onto the file by the unit column** (your own query or a dataframe
join) and save it under a new name. Do not change the existing columns. The
copy has no sidecar of its own, so pass the ORIGINAL's: `sidecar=
"units.csv.abk.json"` (both in Python and in `query_file_segments`).

## Step 3 — Compare

```python
from abkit.local import compare_file, compare_segments

whole = compare_file("units.csv")                     # the whole cutoff
by_platform = compare_segments(
    "units_platform.csv", column="platform", sidecar="units.csv.abk.json"
)
```

Or through MCP (stdio `abk mcp`, files confined to its `--files-root`):
`get_file_info`, `query_file_comparison`, `query_file_segments`.

Read each result:
- `pairs[*]`: `effect`, `left_bound` / `right_bound`, `pvalue`, sizes; a pair
  below `min_units_per_arm` is `withheld` — report it as "too few units", never
  as zero.
- `reproduces_row` (whole-file only): `True` means this install, on the
  unchanged export, gives the numbers the export recorded from the persisted
  row. `False` means it computes differently (a version difference — check
  `algorithm_version` against `settings_algorithm_version`). `None` means
  nothing was claimed (no certified export, a changed file, other settings).
- `settings_verified` is always `None` locally: only the server holds the
  signing key. When the user will publish the numbers, call
  `get_settings_check(settings, signature)` on the server: `verified` says the
  settings are the server's, unaltered; `current` says they are still what the
  experiment is configured with. **Neither says anything about the numbers** —
  a verified signature does not make an exploratory result a decision, and you
  must never present it as if it did.

## Step 4 — Report it honestly

Lead with the confirmatory readout if there is one, then the exploratory
breakdown under a heading that says "exploratory". For each segment give the
effect with its interval and units per arm, mark withheld segments, and close
with the multiplicity caveat. Suggest pre-registering a segment as its own
comparison if it matters for a decision.
