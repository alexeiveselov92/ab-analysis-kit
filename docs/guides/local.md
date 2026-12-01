# Exploring locally (abk export + abkit.local)

Sometimes you want to look at an experiment in a way nobody pre-registered: by
platform, by country, by a cohort you only thought of today. abkit lets you do
that **on your own machine with the team's method**, and it marks every such
number as exploratory, so it is never mistaken for the experiment's decision.

The export carries the unit key, so you can join any attribute of your own (a
platform, a country) onto it by `unit` and split by that column.

The flow has two steps:

1. `abk export` writes one cutoff's **per-unit file** (one row per unit) and a
   **sidecar** describing it.
2. `abkit.local.compare_file` runs the pipeline's own comparison code over that
   file and returns an `ExploratoryResult`.

Both run locally. Nothing is written to the warehouse or to `_ab_*`.

## 1. Export a cutoff

```bash
abk export --select signup_test --metric arpu --out arpu.csv
```

| Option | Meaning |
|---|---|
| `--select`, `-s` | The experiment (must match exactly one) |
| `--metric` | The comparison's metric |
| `--at` | The cutoff, as its full UTC end instant (`'2024-07-03 00:00:00'`; a bare date is refused, because a date in the config means local midnight). Default: the latest computed cutoff. Anything that is not a cutoff of the experiment's grid is refused, and the error lists the nearest ones |
| `--out` | `.csv`, or `.parquet` with `pip install 'ab-analysis-kit[parquet]'` |
| `--profile` | Profile name (default: `profiles.yml`'s `default_profile`) |

`abk export` is read-only and takes no lock. It opens its connection without
`CREATE … IF NOT EXISTS`, so it works for a read-only warehouse user. It loads
the cutoff exactly as `abk run` does (same cohort, same window). The file and
its sidecar are written together: a failed export leaves the previous pair as it
was, never new data beside an old sidecar.

**The file** has the columns `unit`, `variant`, the metric's columns (`value`;
`count`, `nobs`; or `numerator`, `denominator`), then `covariate` (CUPED, already
joined, 0.0 for a unit with no pre-period) and `stratum` when the metric has
them. Units are sorted the way the pipeline sorts them. Floats are written so
that they read back as the same number. A stratum keeps its order: a NUMERIC
stratum becomes a number, a date its ISO text, a UUID its canonical text.

**The sidecar** (`arpu.csv.abk.json`) records the experiment, metric, cutoff,
arm pairs, the comparison's settings (method, params, `method_config_id`,
effective alpha, `min_units_per_arm`), the stratum's type and the file's sha256.
A bootstrap needs the cutoff: its seed is derived from it, exactly as in
`abk run`.

**Certification.** After writing, the export reads the file back, computes it
the way `compare_file` will, and compares that with the persisted row:
- **Certified** when they match. The sidecar records the row's numbers.
- **Not certified** when the warehouse has moved since `abk run` (late events,
  a cohort that kept growing), or when there is no row at that cutoff. The
  command says which.

## 2. Compare

```python
from abkit.local import compare_file, compare_segments

result = compare_file("arpu.csv")          # settings come from the sidecar
for pair in result.pairs:
    print(pair.name_1, pair.name_2, pair.effect, pair.left_bound, pair.right_bound)

# split by any column of the file — e.g. one you joined on by `unit`. The copy
# has no sidecar by name, so pass the original's.
by_platform = compare_segments(
    "arpu_with_platform.csv", column="platform", sidecar="arpu.csv.abk.json"
)
```

An `ExploratoryResult` carries:

| Field | Meaning |
|---|---|
| `exploratory` / `decision_valid` | Always `True` / `False`. Not corrected for multiplicity, and not a decision: the confirmatory readout is the one `abk run` persists |
| `pairs` | One result per declared arm pair: effect, p-value, bounds, sizes. A pair below `min_units_per_arm` is `withheld`, as in the pipeline |
| `reproduces_row` | A self-consistency check of the file and its sidecar. `True`: this install, on the unchanged file, under the settings it was exported with, gives the numbers the export recorded from the persisted row. `False`: it gives other numbers, meaning this abkit computes the method differently (check the version), or the sidecar's recorded rows were edited. `None` in every other case: no sidecar, an uncertified export, a file changed since export (its digest differs), other settings or remapped columns. `reproduces_note` says which. The sidecar is not signed, so this is evidence about the install, not about the warehouse |
| `settings`, `method_config_id`, `algorithm_version` | What it was computed with |
| `settings_verified` | `None`: the settings were not checked on this machine (a hosted server can sign them; only it can check the signature) |

`compare_segments(path, column=...)` runs the same comparison once per distinct
value of a column. Every result is exploratory and none claims to reproduce a
row. Each segment draws its own bootstrap seed. More than `max_segments`
(default 20) distinct values is refused, not truncated: a subset of segments
would read as the whole breakdown.

**Bringing your own file.** Any CSV or Parquet with one row per unit works.
Get the settings from the project, and map columns named differently:

```python
from abkit.local import compare_file, settings_for

settings = settings_for("/path/to/project", "signup_test", "arpu")
result = compare_file(
    "my_units.csv",
    settings,
    sidecar=False,
    columns={"unit": "user_id", "variant": "arm", "value": "gross"},
    stratum_type="int",  # how to read a CSV's stratum column, when there is one
)
```

Without a sidecar there is no cutoff, so a bootstrap method is refused: its seed
could not match the pipeline's.

## Without warehouse access: the server's SQL

When only an abkit server is reachable, `get_unit_query(experiment, metric)`
returns the SQL behind one cutoff's per-unit data, never the rows. The server
must run with `--expose-sql`. The reply carries:

- `metric_sql`, the cumulative window exactly as `abk run` renders it. Run it
  with your own warehouse access and save the result, e.g. `units.csv`.
- `preperiod_sql`, present only for CUPED from a pre-period. Run it too and save
  it, e.g. `pre.csv`. `join_rule` describes how it attaches: a left join on the
  unit, with a missing unit or NULL value taking 0.0. `compare_file` applies
  this rule for you.
- `sidecar`: save it next to the result as `units.csv.abk.json`. It names the
  file's columns, so the native column names need no mapping.
- `signature`, present when the server holds a signing key.

```python
result = compare_file("units.csv", covariate_file="pre.csv")
```

A CSV turns a stratum into text, and the order of the strata decides a
stratified resample. So for a stratified comparison a CSV is refused until you
pass `stratum_type` (the stratum column's type in the warehouse, e.g. `"int"`),
or save the result as Parquet, which keeps the type. A CUPED file without its
pre-period result is refused with a message naming `covariate_file`. An
experiment with no enrolled units yet is refused rather than rendered. Nothing
is certified on this route, so `reproduces_row` is `None`.

**Through an agent.** The stdio `abk mcp` serves the same computation as tools,
confined to its `--files-root` (by default the served project's root; never `/`
or the home directory). A file over 512 MB, or a Parquet file over 20 million
rows, is refused there; use the library directly for those. The tools are:
- `get_file_info`;
- `query_file_comparison`;
- `query_file_segments`.

The packaged `abk-explore-locally` skill (from `abk init-claude`) walks an agent
through the whole flow, and keeps it from reporting an exploratory number as a
verdict.

## Signed settings

A server started with `ABK_SERVE_SETTINGS_SECRET` signs the settings it hands
out (`get_method_settings`, and the sidecar of `get_unit_query`). The key never
leaves the server, so a local result always reports `settings_verified: None`.
To check a result before publishing it, send its `settings` and `signature` to
the server's `get_settings_check`:
- `verified` means these are the settings the server issued for this project,
  unaltered. The project is part of what is signed.
- `current` means they still match the experiment's configuration. A signature
  outlives a later change of method or alpha, and `current` is what catches it.

Neither proves a number was computed with the settings.

## What is refused

- **The sequential (always-valid) mode.** Its interval width is anchored at the
  series' first usable look, which one cutoff cannot reproduce. Both
  `abk export` and `compare_file` refuse it rather than show a fixed interval
  as if it were that one.
- **Settings whose `method_config_id` does not match the method they name** on
  this install. That means the dict was edited, or this abkit computes the
  method differently. It is an integrity and version check, not proof that the
  numbers came from the team's settings.
- A paired method (`paired-t-test`, …): it needs one unit observed under both
  arms, and the pipeline refuses it for the same reason.
- A file with a duplicated unit in one arm, an arm the settings do not declare,
  a non-numeric metric cell, or text that is not UTF-8.
