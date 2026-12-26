abkit (ab-analysis-kit) analyses A/B experiments. A project is a folder with
`abkit_project.yml`, `profiles.yml` (the warehouse connection), `experiments/*.yml`
(the primary entity: arms and split, the window, comparisons) and `metrics/*.yml`
(reusable YAML + one-row-per-unit SQL). The `abk` CLI runs an experiment through
load → compute → readout and keeps its results in `_ab_*` tables; the readout says
WIN / LOSE / FLAT / INCONCLUSIVE for every declared arm pair.

This server answers in abkit's own terms (experiments, verdicts, the cumulative
series, A/A calibration, planning) and serves the abkit guides for the installed
version, so they always match the `abk` you run.

How people ask: they name an EXPERIMENT ("what's wrong with winter_sale?") or a
metric, and quote the web ("it says Needs a fix"). A project is only the folder
that holds them — most servers serve one, and then `project` can be left out.
Never pass an experiment's name as `project`.

- "What about experiment X" → `get_readout(name=X)`; its `web` says what the web
  shows and why (`label` Needs a fix / To decide / Running / Upcoming / Finished,
  `word`, `why`, `notes`). Then `get_results_overview(name=X)` for every metric.
  Answer from these; do not ask the person where a label is shown.
- "Which experiments need attention" → `list_experiments`, grouped by `web.label`.
- Hand over the `url` a reply carries rather than describing where to click.
- Before answering anything detailed about configuration, methods or commands,
  call `list_guides`, then `get_guide(topic)` (or `get_guide(topic, section)` for one
  part), or `query_guides(query)`. Don't guess field names, defaults or flags.
- For a task, follow its workflow guide: `workflow/setup-project` (connect the
  warehouse), `workflow/new-metric`, `workflow/new-experiment`, `workflow/plan`
  (size before launch), `workflow/validate` (A/A calibration), `workflow/explore`
  (tune a method live), `workflow/explore-locally` (an unplanned breakdown),
  `workflow/feedback` (report a bug upstream).
- Check an experiment or metric YAML with `get_config_check(yaml, kind)` before
  writing it; `abk run --steps validate` runs the full project check.
- Check SRM before trusting an effect. A verdict is a ship decision only for a
  `vs_control` pair. Planning numbers are per CONTROL arm unless a field says total.
- Never edit `_ab_*` tables by hand. Editing a method's identity params starts a new
  results series; `abk clean` prunes the old one.
- With no project open, the project tools answer an error and the guides still work:
  help the user create one with `abk init <name>`, then restart this server with
  `--project <path>`.
