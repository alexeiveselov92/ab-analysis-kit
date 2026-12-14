<a href="https://abkit.pipelab.dev">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/alexeiveselov92/ab-analysis-kit/main/assets/abkit-lockup-dark.svg">
    <img src="https://raw.githubusercontent.com/alexeiveselov92/ab-analysis-kit/main/assets/abkit-lockup.svg" alt="abkit" width="220">
  </picture>
</a>

[![PyPI](https://img.shields.io/pypi/v/ab-analysis-kit.svg?color=6A45C4)](https://pypi.org/project/ab-analysis-kit/)
[![Python](https://img.shields.io/pypi/pyversions/ab-analysis-kit.svg)](https://pypi.org/project/ab-analysis-kit/)
[![Docs](https://img.shields.io/badge/docs-abkit.pipelab.dev-6A45C4)](https://abkit.pipelab.dev)
[![License: MIT](https://img.shields.io/badge/license-MIT-1B1916)](https://github.com/alexeiveselov92/ab-analysis-kit/blob/main/LICENSE)

**A/B experiments as code: plan them, analyze them, and give your team one answer.**

`ab-analysis-kit` (CLI `abk`) analyzes A/B experiments straight from your warehouse. You describe an experiment and its
metrics in YAML + SQL. abkit computes every metric's effect, interval and p-value at each look, says whether the change
won, lost or is not clear yet, and writes the numbers and the verdict back to the warehouse. Your team reads the same
answer in a web app, an HTML report, a chat message, a BI dashboard or an AI agent.

**Docs and guides → [abkit.pipelab.dev](https://abkit.pipelab.dev)**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/alexeiveselov92/ab-analysis-kit/main/website/public/shots/web-list-dark.jpg">
  <img src="https://raw.githubusercontent.com/alexeiveselov92/ab-analysis-kit/main/website/public/shots/web-list-light.jpg" alt="The abkit web app: every experiment with its verdict, effect and interval" width="100%">
</picture>

## Why abkit

- **The verdict is computed once.** The web app, the report, notifications, the BI tables and the agent all read the
  same stored decision, so two screens never disagree about one experiment.
- **Every look is honest.** Results are cumulative from the start date, so you watch the estimate settle instead of
  reading one number on the day you happened to check. Multiple-testing correction, guardrails and the sample-ratio
  check are part of the verdict, not a footnote.
- **You can prove the method works on your data.** `abk validate` runs A/A tests on your own warehouse and shows each
  metric's real false-alarm rate — before anyone trusts a winner.
- **It is plain files.** Experiments and metrics live in git next to your SQL, are reviewed like code, and run with
  one command from cron, Prefect or CI.

## What you can do

**Plan before launch**

- `abk plan` (and the web app's **Plan** page) says how long the test must run to see the effect you care about,
  from the metric's own history.
- Size it on the people the change actually reaches (`audiences/`), add the traffic you expect from a campaign or a new
  market, and count the days a metric needs to mature (day-7 retention: 7). After launch, abkit checks who really came
  against that forecast.

**Analyze while it runs**

- Methods: t-test, z-test for conversions, CUPED variance reduction, ratio metrics (delta method), Mann–Whitney and a
  bootstrap family (plain, paired, Poisson, post-normed). A new method is one class.
- Two or more groups: every declared pair gets a verdict, and each main metric names the leader — or says why it
  cannot.
- Bonferroni, Holm or Benjamini–Hochberg; guardrail metrics; opt-in always-valid intervals for checking every day.
- Each metric declares which way is good, so a rise in cost reads as worse, not as a win.

**Share the result**

- **Web app** (`abk serve`): experiments with filters, tags and owners; every metric of an experiment on one page; a
  metric's history across experiments; the plan; the checks (sample ratio, A/A false alarms, traffic against the
  forecast). Behind your gateway for the team, or on localhost.
- **HTML report** (`abk run --report`): one self-contained file per experiment.
- **Notifications** (`abk run --notify`): Slack, Telegram, email, Mattermost, Discord, Teams, Google Chat, ntfy or a
  webhook — when the verdict changes, not on every run.
- **BI**: results, verdicts and per-look checks land in plain tables (`_ab_results`, `_ab_readouts`, `_ab_rollups`,
  `_ab_cohort_looks`) any BI tool can read.
- **AI agents** (`abk mcp`): any MCP client reads your experiments and verdicts, plans tests and drafts configs, with
  the abkit guides for the version you run.

## Install

```bash
pip install "ab-analysis-kit[clickhouse]"   # or [postgres], [mysql], [all-db]
pip install "ab-analysis-kit[serve]"        # + the web app and the MCP server
```

Python 3.10+. ClickHouse, PostgreSQL and MySQL are supported.

## Quick start

```bash
abk init my_ab_project && cd my_ab_project       # a runnable example project with a seed dataset
clickhouse-client --multiquery < seed/seed_dataset.clickhouse.sql
abk run --select example_signup_test --report     # compute every look, write reports/example_signup_test.html
abk serve --project "$PWD" --insecure-no-auth     # the web app on localhost (no auth: a local trial only)
```

An experiment is one YAML file:

```yaml
name: example_signup_test
start_ts: 2024-07-01
horizon_ts: 2024-07-15         # exclusive end
cadence: 1d                    # one look per day
unit_key: user_id

assignment:                    # who saw what: abkit reads it and never randomizes
  query_file: sql/example_assignment.sql
  variants: [control, treatment]
  expected_split: {control: 0.5, treatment: 0.5}

comparisons:
  - metric: example_signup_cr
    is_main_metric: true
    desired_direction: increase
    method: {name: z-test, params: {test_type: relative}}
  - metric: example_arpu
    desired_direction: increase
    method: {name: cuped-t-test, params: {test_type: relative, covariate_lookback: 14d}}
```

A metric is reusable YAML + SQL that returns one row per user; the `ab.*` macros join the experiment's cohort for you.
The [quickstart](https://abkit.pipelab.dev/getting-started/quickstart/) walks through the whole project.

## How it works

```
experiments/*.yml ─┐
metrics/*.yml+SQL ─┴─▶ load cohort ─▶ sample-ratio check ─▶ compute each look ─▶ verdict ─▶ warehouse tables
                                                                                              ├─▶ web · report · alerts
                                                                                              └─▶ BI · AI agents
```

The statistical core is pure numpy/scipy and is tested against a captured reference engine to a relative 1e-9. No
number changes without a version bump, a changelog entry and an A/A check.

## Documentation

- [Quickstart](https://abkit.pipelab.dev/getting-started/quickstart/) · [Installation](https://abkit.pipelab.dev/getting-started/installation/) · [Connect your AI agent](https://abkit.pipelab.dev/getting-started/ai-agents/)
- Guides: [experiments](https://abkit.pipelab.dev/guides/experiments/) · [metrics](https://abkit.pipelab.dev/guides/metrics/) · [methods](https://abkit.pipelab.dev/guides/compute-methods/) · [planning](https://abkit.pipelab.dev/guides/plan/) · [reading a readout](https://abkit.pipelab.dev/guides/reading-a-readout/) · [A/A validation](https://abkit.pipelab.dev/guides/validate/) · [the web app](https://abkit.pipelab.dev/guides/serve/) · [notifications](https://abkit.pipelab.dev/guides/notification-channels/)
- [Changelog](https://github.com/alexeiveselov92/ab-analysis-kit/blob/main/CHANGELOG.md) · [Roadmap](https://github.com/alexeiveselov92/ab-analysis-kit/blob/main/ROADMAP.md)

## Status and contributing

abkit is in **alpha**: the config format and the API can still change between minor versions, and every change is in
the [changelog](https://github.com/alexeiveselov92/ab-analysis-kit/blob/main/CHANGELOG.md). Contributor setup,
conventions and design contracts are in [CLAUDE.md](CLAUDE.md) and [docs/specs/](docs/specs/).

abkit is the sibling of [detectkit](https://dtk.pipelab.dev) (metric monitoring and anomaly detection) and shares its
design: CLI first, declarative config, any SQL warehouse.

## License

[MIT](https://github.com/alexeiveselov92/ab-analysis-kit/blob/main/LICENSE)
