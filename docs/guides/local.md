# Exploring locally (abk export + abkit.local)

Sometimes you want to look at an experiment in a way nobody pre-registered: by
platform, by country, by a cohort you only thought of today. abkit lets you do
that **on your own machine with the team's method**, and it marks every such
number as exploratory, so it is never mistaken for the experiment's decision.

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
| `--method` | Which method, when several comparisons share the metric |
| `--at` | The cutoff, as its UTC end instant (`'2024-07-03 00:00:00'`). Default: the latest computed cutoff. Anything that is not a cutoff of the experiment's grid is refused, and the error lists the nearest ones |
| `--out` | `.csv`, or `.parquet` with `pip install 'ab-analysis-kit[parquet]'` |
| `--profile` | Profile name (default: `profiles.yml`'s `default_profile`) |

`abk export` is read-only and takes no lock. It opens its connection without
`CREATE … IF NOT EXISTS`, so it works for a read-only warehouse user. It loads
the cutoff exactly as `abk run` does (same cohort, same window).

**The file** has the columns `unit`, `variant`, the metric's columns (`value`;
`count`, `nobs`; or `numerator`, `denominator`), then `covariate` (CUPED, already
joined, 0.0 for a unit with no pre-period) and `stratum` when the metric has
them. Units are sorted the way the pipeline sorts them. Floats are written so
that they read back as the same number.

**The sidecar** (`arpu.csv.abk.json`) records the experiment, metric, cutoff,
arm pairs, the comparison's settings (method, params, `method_config_id`,
effective alpha, `min_units_per_arm`), and the stratum's type. A bootstrap
needs the cutoff: its seed is derived from it, exactly as in `abk run`.

**Certification.** After writing, the export recomputes the cutoff and compares
it with the persisted row:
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

by_country = compare_segments("arpu.csv", column="stratum")
```

An `ExploratoryResult` carries:

| Field | Meaning |
|---|---|
| `exploratory` / `decision_valid` | Always `True` / `False`. Not corrected for multiplicity, and not a decision: the confirmatory readout is the one `abk run` persists |
| `pairs` | One result per declared arm pair: effect, p-value, bounds, sizes. A pair below `min_units_per_arm` is `withheld`, as in the pipeline |
| `reproduces_row` | `True`/`False` only for a **certified** export compared under its own settings; `None` otherwise (see `reproduces_note`). `False` means this install computed something other than the pipeline did: an edited file, other settings, or a different abkit version |
| `settings`, `method_config_id`, `algorithm_version` | What it was computed with |
| `settings_verified` | `None`: the settings were not checked on this machine (a hosted server can sign them; only it can check the signature) |

`compare_segments(path, column=...)` runs the same comparison once per distinct
value of a column. Every result is exploratory and none claims to reproduce a
row. Each segment draws its own bootstrap seed. More than `max_segments`
(default 20) distinct values is refused, not truncated: a subset of segments
would read as the whole breakdown.

**Bringing your own file.** Any CSV or Parquet with one row per unit works. If
its columns are named differently, map them in a sidecar's `columns`
(`{"unit": "user_id", "variant": "arm", "value": "gross"}`), or pass the settings
explicitly:

```python
from abkit.local import compare_file, settings_for

settings = settings_for("/path/to/project", "signup_test", "arpu")
result = compare_file("my_units.csv", settings, sidecar=False)
```

Without a sidecar there is no cutoff, so a bootstrap method is refused: its seed
could not match the pipeline's.

## What is refused

- **The sequential (always-valid) mode.** Its interval width is anchored at the
  series' first usable look, which one cutoff cannot reproduce. Both
  `abk export` and `compare_file` refuse it rather than show a fixed interval
  as if it were that one.
- **Settings whose `method_config_id` does not match the method they name** on
  this install. That means the dict was edited, or this abkit computes the
  method differently. It is an integrity and version check, not proof that the
  numbers came from the team's settings.
- A file with a duplicated unit in one arm, an arm the settings do not declare,
  or a non-numeric metric cell.
