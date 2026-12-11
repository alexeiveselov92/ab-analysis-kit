---
paths:
  - "abkit/pipeline/readout.py"
  - "abkit/pipeline/readout_snapshot.py"
  - "abkit/database/internal_tables/_readouts.py"
  - "tests/pipeline/test_readout_snapshot.py"
  - "docs/specs/m18-implementation-plan.md"
  - "abkit/reporting/**"
  - "abkit/tuning/**"
  - "abkit/notify/**"
  - "abkit/validate/**"
  - "abkit/planning/**"
  - "abkit/stats/srm.py"
  - "web/src/**"
  - "tests/reporting/**"
  - "tests/tuning/**"
  - "tests/notify/**"
  - "tests/e2e/test_multi_arm_decisions.py"
  - "docs/specs/m14-implementation-plan.md"
---
# abkit architecture — decisions

> The multi-arm decision layer (M14): verdicts per declared pair, the rollup, every surface that reads them. Part of the contributor rules, split out of [architecture.md](../architecture.md) (the always-loaded core) and loaded only when a session touches a matching path. Same rule as the core: this file must never claim unbuilt code exists.

### M14 DEC-2 facts an assistant must know (the decision layer)

- **`evaluate()` verdicts every DECLARED pair, and `PairVerdict.role` says
  which is which.** `vs_control` is a ship decision; `treatment_pair` is
  evidence about two treatments and says nothing about either against the
  baseline. A `WIN` on `(B, C)` means "C beat B in the desired direction",
  never "ship C" — and the distinction is a FIELD because three renderers need
  it (the STAT-1 `family_divergence` lesson: a fact several surfaces need is
  API, not something each re-infers from `name_1 == control`).
- **`_pair_verdict` is reused with ZERO decision-logic changes** — it never
  needed the first arm to be the baseline. Its parameters were renamed
  `control`/`treatment` → `name_1`/`name_2` (and `_guardrail_statuses`'s with
  them), because a parameter called `control` holding a treatment is a name
  this codebase does not keep.
- **Verdict ORDER is load-bearing.** Every control-anchored verdict comes
  first, in the exact sequence `0.8.0` emitted them, then the treatment pairs —
  so the `0.8.0` list is a literal PREFIX. That is what keeps `verdicts[0]` on
  the same pair even when a declared `assignment.control` puts a treatment pair
  FIRST in `contrast_pairs()`. Since DEC-4 that is no longer the dashboard
  headline, but the order is load-bearing twice over: `ship_decisions` yields a
  literal `0.8.0` prefix, and `_headline_verdict` falls back to `ship[0]` when
  no arm won.
- **The read-time family does not move, structurally.** `_build_sig_map` is
  built from ROWS, and the treatment-pair rows were already in it under
  `all_pairs` — so verdicting a row already in the family cannot move a
  threshold. Verified by diffing `evaluate()` against a live `main` module
  across 8 configurations: every control-anchored verdict identical field for
  field, `rationale` and `caveats` strings included.
- **THREE surfaces had to be held control-anchored in the same WP**
  (`notify/dispatch.py`, `reporting/builder.py`, `tuning/overview.py`). All
  three iterate `readout.verdicts` unconditionally, so without the filter a
  three-arm experiment would have tripled its notification volume (and minted
  dedup state rows for pairs nobody asked about) and rendered a `WIN` on a
  `B vs C` card as a ship recommendation — on the report AND in explore's
  Review mode, which renders every matching verdict. Their own pre-existing
  tests caught it: 10 failures in exactly those three places.
  **DEC-3 released the `reporting/builder.py` one and DEC-4 released the rest**
  — do not re-add a filter in either place, it would silently undo the WP.
  What survives is not a hold: `overview.py` still narrows to ship decisions for
  the HEADLINE candidates and the row's `guardrail_regressed` OR (a regression
  between two treatments says nothing about harm relative to control), and
  `notify/dispatch.py`'s filter is permanent under D7 — a treatment pair is
  evidence, and a three-arm experiment must not triple its message volume.
- **`guardrail_policy: block` does not cap a treatment pair**, and the reason
  is not taste. The cap fires on WIN and never on LOSE, while "B is ahead of C"
  is a WIN stored one way and a LOSE stored the other — so leaving it on made
  the rollup's separation claim depend on the ARBITRARY declaration order of
  the arms. Measured: identical data and an identical guardrail regression gave
  `separated` under one `variants` order and `co_leaders` under another.
- **`_leader_beats` reads the VERDICT WORD, not raw significance** — the word
  already carries the SRM gate, the pre-horizon refusal, the demotion gate, the
  stabilization scan and the family rule, so re-deriving from signs would be a
  second, looser decision rule for a pair whose verdict is sitting right there.
  It takes no `desired_direction`: `_pair_verdict` has already resolved the
  word against it, and applying it twice flips the answer on a `decrease`
  metric.
- **The rollup classifies each other arm into THREE states, not two**: beaten,
  undecided (we looked, they did not separate) and **untestable** (no rows, a
  demoted latest look, or pre-horizon). Collapsing the last two reported
  measured non-separation about a pair nobody compared — reachable with no
  config edit, since the treatment pair holds the two smallest arms and demotes
  first. `untested` outranks `co_leaders` when both apply.
- **`PairVerdict.judged` is what makes that possible.** It is the same flag the
  Fork B caveat is gated on (`family_consulted` — set immediately before the
  significance rules run), exposed: "the rules ran", whatever they concluded. A
  quiet-but-underpowered INCONCLUSIVE is judged; an SRM-gated one is not. The
  alternative was reading `rationale` STRINGS, which is how prose becomes API.
- **`separation` has a FOURTH state, `no_leader`**, which the design's table did
  not have. Without it the commonest experiment in the world — nobody won —
  reads `separated`, because `indistinguishable` is empty. `untested` would be
  the opposite lie.
- **A rollup never speaks over a gate.** Under a failed SRM gate it names the
  gate instead of reporting "no arm beat control"; pre-horizon it says nothing
  could be judged yet. That is the DEC-1 `_srm_from_series` failure mode one
  level up — a broken assignment reading as an ordinary null result.
- **`losers` and `indistinguishable` are disjoint by construction.** An arm the
  baseline beat is not a candidate for leadership, and listing it as an
  unresolved co-leader put the same arm in both fields of one payload — two
  fields of one rollup contradicting each other, which no renderer can paper
  over.
- **The unreachable control-pair guard RAISES.** `(control, treatment)` is
  always in `contrast_pairs()` (enumerated over 2–5 arms × every declaration ×
  both `contrasts` values), so a `continue` there would drop a ship decision in
  silence and shift the dashboard's headline to another pair.

### M14 DEC-3 facts an assistant must know (the report reads the decision layer)

- **Opening the payload opened THREE readers, not the one the WP is named
  after.** `payload["verdicts"]` is read by `report.ts`, by `tuning/payload.py`
  (the report payload rides into the cockpit VERBATIM — except this key now) and
  by `cli/commands/run.py`'s `Report →` line. The latter two print the verdict
  WORD with nothing beside it, so both hold at control-anchored through the one
  `reporting.builder.ship_decisions` until DEC-4. This is DEC-2's
  three-surfaces lesson one level down; the payload keys added are `role` on
  every verdict plus `rollups` and `leaders_agree`, all ADDITIVE (no
  `PAYLOAD_VERSION` bump — the `contrasts`/`control` precedent).
- **`ship_decisions` is the one place the rule is written FOR A BAKED PAYLOAD,
  and it is honor-system.** `tuning/overview.py` and `notify/dispatch.py` filter
  `PairVerdict` OBJECTS off the readout instead (DEC-2's holds) — two forms, two
  types, and unlike `grid()` / `contrast_pairs()` / `ExperimentConfig.control`
  there is no AST gate. An absent `role` reads as `vs_control`: every payload
  baked before `0.9.0` is control-anchored by construction.
- **A seam is only a hold if the surface still CALLS it.** Reverting
  `_emit_experiment_report` to the pre-DEC-3 inline join left all fifteen CLI
  tests green, because they exercised the extracted `_verdict_note` directly.
  The DEC-1 lesson restated: a rerouted surface owes a behavioural assertion at
  the surface (here, a monkeypatched sentinel asserted on the printed line).
- **`isMultiArm(payload)` is the ONE gate behind every DEC-3 affordance** — the
  overview, the pair selector, the evidence group and the leaders chip. Four
  ad-hoc gates left the §0.2 two-arm claim resting on a coincidence in one of
  them (the selector's `blocks.length > 1` is false at two arms anyway) and on a
  derivation in another (a `treatment_pair` verdict cannot exist below three
  arms). `leaders_agree` is why the gate is not decorative: with two main
  metrics and two arms both rollups name the same single treatment, so the chip
  would fire on a tautology, on a page `0.8.0` rendered without one.
- **"Byte-identical at two arms" means the rendered DOM, not the file.** The
  payload gains keys and the injected stylesheet grows, so the baked HTML
  differs; what was measured (same payload through the `main` bundle and this
  one) is that `mount.innerHTML` is character-for-character identical and every
  `0.8.0` payload field reproduces. DEC-6's gate must be written that way.
- **The renderer must not re-word a decision the readout already worded.** A
  static separation label mapped `no_leader` to "no arm beat the control" — but
  that state also covers a FAILED SRM GATE and "nothing judged yet", each worded
  differently by the readout precisely because a rollup must not speak over a
  gate. The chip now NAMES THE STATE and is suppressed when there is no leader;
  the claim is `rollup.rationale`, rendered verbatim. Same rule, second
  instance: `indistinguishable` merges "compared and undecided" with "could not
  be compared", so its members are tagged **`not separated`**, never
  `co-leader` — which would assert measured parity about a pair nobody
  measured. (Named limitation: the payload cannot express that split.)
- **The arm table does not rank.** `desired_direction` is deliberately not in
  the payload; a renderer sorting by effect would put the leader LAST on a
  `decrease` metric. Declaration order, with the leader named by its chip.
- **The pair selector's default falls back to whatever HAS data.** DEC-1's
  documented window — a control declared on a running experiment — leaves every
  control-anchored pair present-but-EMPTY while the old treatment pairs hold the
  series, so an orientation-only default opened three empty boxes and hid three
  real charts.
- **A hidden canvas fits to zero, and jsdom cannot see it.** Revealing a block
  re-fits the charts it owns (tracked by the `charts.slice(first)` each block
  appended). jsdom has no 2D context, so the whole suite takes the fallback path
  and `charts` is EMPTY — deleting the re-fit left every test green. The gate is
  `renderWithCanvas` in `web/test/smoke.mjs`, which stubs the context and a
  layout where a canvas under a `hidden` ancestor measures zero.
- **A report gets printed.** `hidden` blocks and collapsed `<details>` do not
  reach paper, and before DEC-3 nothing on the page could hide a CHART — an
  `@media print` rule reveals both, because the interactive default is about
  scrolling, not about what the document contains.

### M14 DEC-4 facts an assistant must know (the other surfaces)

- **The dashboard headline is a ROLLUP, and the pair behind it is the leader's
  own vs-control verdict.** `readout.verdicts[0]` is dead as a headline — at
  three arms it presented an arbitrary arm as the experiment's result on the
  project-level cockpit. Config order stays the METRIC convention (D2 refused to
  invent a metric priority, so no "worst-of" rule across metrics is available);
  what changed is which ARM inside that metric answers. Every stat cell follows
  it, the sparkline and the demotion chip included — the mutation that left them
  on `ship[0]` survived 769 tests before the review.
- **The row's multi-arm gate counts DISTINCT TREATMENTS among the ship
  decisions.** Testing for a `treatment_pair` verdict is WRONG: under
  `contrasts: vs_control` no such pair is ever computed, so a three-arm row
  would move its cells to the leader while rendering nothing that says which arm
  they belong to. The report and the CLI gate on `arms.length`; the row has no
  arm count, and the treatment count is the exact, config-independent
  equivalent.
- **`guardrail_regressed` stays ORed over the SHIP decisions only**, and
  `leader`/`separation` on the row describe the HEADLINE metric — the same
  scope as `rationale`/`caveats`, so every top-level cell talks about one thing.
  `rollups` carries the rest.
- **The dedup signature is a TRIPLE now**, and both halves of the third term are
  deliberate. `rollup_signature` includes the LEADER only when the rollup
  `separated` it: the leader is a raw argmax, the one term the stabilization
  scan does not smooth, so under `co_leaders` — where the rollup is *saying the
  arms are indistinguishable* — keying on which polled higher flips the
  signature on about half the runs of a genuinely tied pair.
- **A state row written before `0.9.0` DROPS the term.** Every `0.9.0` readout
  signs a non-null rollup and every stored row holds NULL, so a naive comparison
  makes the first upgraded run re-announce 100% of the dedup population, most of
  it textually identical to what was already delivered. The next announcement
  writes a signature and dedup resumes at full strength.
- **`arm_count` gates the channel line and lives on the payload**, so all nine
  channels get it from `build_context()` — the NTF-4 rule that content comes
  from `build_context`, never from a donor-shaped alert object, paying off
  again. `rollup_rationale` rides too, because `no_leader` covers three facts
  and a channel that synthesized prose for it said "No arm beat the control" to
  every young three-arm experiment. The whole line is suppressed under a failed
  SRM gate: `srm_flag` is the experiment-wide gate while a verdict is judged on
  its own pair's latest row, so a leader CAN be named while the gate is red.
- **The rollup on a message is the verdict's OWN metric** (`_rollup_for`), never
  the experiment's first — a message about `orders` carrying `revenue`'s leader
  would name an arm the reader cannot find in the numbers beside it.
- **Explore's verdicts and rollup are BAKED** — the report payload rides into
  the explore payload at page build, so they do not follow a knob turn while
  every chart on the page does. Review is the one panel where a live knob and a
  stale recommendation sit inches apart, so the PAGE says so, not just the
  source. `tuning/payload.py` must never re-acquire a `ship_decisions` filter.
- **Remembering the pair-selector INDEX is remembering the pair.** `builder.py`
  computes `contrast_pairs()` once per experiment and hands the same ordered
  list to every metric entry, so index i is the same `(c, t)` everywhere in one
  payload. The clamp on metric switch defends that invariant, not an observed
  shape.
- **The CLI line is the rollup, not the words.** Per-pair verdicts with an arm
  suffix do not survive a legal config: `ship_decisions` is metric-blind, so at
  two main metrics the same arm prints twice with contradictory verdicts, and at
  five arms the line passes 160 characters.
- **A `var(--abk-*)` reference nothing defines is invisible to every other
  gate**, and in a SHORTHAND it drops the whole property rather than one colour
  — the `arm vs arm` pill lost its box that way. `tests/tuning/
  test_brand_token_references.py` is the gate; two invented tokens shipped in
  one WP before it existed.

### M14 DEC-5 facts an assistant must know (the supporting instruments)

- **The A/A placebo is the calibrated CONTRAST, not the cohort.** Pooling every
  arm sized a design nobody runs: at three even arms 1/3-vs-2/3 over three arms'
  units against a live 1/2-vs-1/2 over two. The FPR column is blind to it (a
  null is a null at any n) and power/achieved-MDE are not — one column wide, and
  it is the column the Recommended row reads. The STAT-2 lesson in a second
  place: an instrument can be blind along one axis while wrong along another.
- **This is M14's ONE exception to "no persisted number moves."** Multi-arm
  `_ab_aa_runs` power/achieved-MDE/coverage change. It is an INSTRUMENT reading,
  not a `_ab_results` number and not a method's math, so no `ALGORITHM_VERSION`
  applies — but a CHANGELOG entry does, and it says so plainly.
- **`calibrated_contrast()` is a SELECTOR, not a fourth factory** — it picks one
  pair out of `contrast_pairs()`, never enumerates, so the STAT-1b AST gate has
  nothing to say. Not `contrast_pairs()[0]`: with a late-declared control that
  entry is a treatment pair.
- **The arm filter preserves `variants()` order, not `arms` order**, and
  `_share_a`'s denominator is the pair. Both exist so a two-arm run is unmoved,
  and at two arms the pair IS the split — the byte-identity claim rests on that
  coincidence, so assert it rather than assume it.
- **The disclosure rides the VERDICT and is silent at two arms** (the M7 WP6
  lesson again). Silent because `_ab_aa_runs.verdict` is PERSISTED: leaking the
  suffix at two arms moves a `0.8.0` string, and the mutation that did so
  survived the whole suite before the review.
- **The calibration LOOKUP does not know about the pair.** A `0.8.0` multi-arm
  green row still matches and still lights explore's D3 chip, on numbers measured
  for a design the engine no longer runs. Re-run `abk validate` after upgrading.
  *(DEC-5 recorded this as "`cell_hash` does not know about the pair" — true, but
  not the cause: `find_calibration` matches on `(metric, method_config_id,
  alpha)` and never reads the hash, so widening it fixes nothing. See the DEC-6
  facts below for the decision and the real fix's shape.)*
- **`abk plan` sizes the RATIO, not the arm.** `achievable_mde`/`achieved_power`
  come off `moments.observed_ratio` and never see `plan_ratio`, so only
  `required_n` is that contrast's — printing the others per pair was the
  headline's number under another pair's name. The collapse test is on the
  RATIOS: with no target MDE every `required_n` is `None`, and a numeric test
  called a 60/30/10 split "even".
- **A plan can be ✓ powered on its headline and unpowered on a declared
  contrast.** Each line carries its own flag, and the binding contrast is named
  beside the runtime it does not describe.
- **`srm_culprit` is a DECOMPOSITION, never a second gate**, and it is
  **chi-square only**: the sub-day e-process flag is a running MAX over earlier
  looks, so decomposing the CURRENT counts of a since-rebalanced cohort named an
  arm at noise magnitude in the OPPOSITE direction, as the diagnosis.
- **A Pearson residual is not a z-score.** Its null sd is `√(1−p)`, so the "σ"
  the first draft printed overstated by up to 30%; the ~N(0,1) quantity is the
  ADJUSTED residual, which under a strongly uneven declared split can name a
  DIFFERENT arm (~14% of imbalanced draws). Named follow-up, not a silent swap.
- **Three surfaces read one server-computed culprit** (report, explore, CLI) —
  the DEC-2 `role` rule. **The dashboard is the exception, structurally**: its
  row reads `_ab_results`, whose `size_1`/`size_2` are metric units (trials, for
  a fraction metric), so a culprit derived from them would be a second diagnosis
  that can contradict the report.

### M14 DEC-6 facts an assistant must know (the exit gate)

- **`tests/e2e/_m14_baseline.py` runs UNCHANGED in a `v0.8.0` worktree**, which
  is the whole reason the gate can compare against the release instead of against
  HEAD (the STAT-6/M10 discipline). It uses only entry points whose signatures
  are identical at both ends (`run_experiment`, `build_report_payload`,
  `build_experiment_row`, `dispatch_experiment_signals`, `run_validation`,
  `evaluate`, plus the session/factory helpers `load_session`,
  `build_explore_payload`, `aa_run_records` and `ChannelFactory` — checked, not
  assumed: none of them moved a `def` line), reads no field M14 added, and seeds its own per-arm lifts rather
  than calling `synthetic_ab.seed_all_events` (which lifts only the arm literally
  named `treatment`). **Regenerate the golden ONLY from a released checkout.**
- **"Byte-identical" is the WRONG claim for a rendering surface, and the gate says
  so in code.** `assert_reproduces` demands that every `0.8.0` field reproduce and
  that the ONLY differences be an enumerated set of added paths
  (`ADDED_TWO_ARM`, normalised so `verdicts[3].role` and `verdicts[0].role` are
  one entry). A second test asserts every declared addition is actually PRODUCED —
  otherwise the set is a wish list, the DEC-3 dead-hold failure one level up.
- **An ADDED key is exempt from value comparison, so every added path must DECLARE
  its expected value** (`ADDED_VALUES`, with a roster test that fails on any path
  declaring neither a value nor a structured assertion). Three paths were free
  before that: `_ab_experiments.control` could name the LAST arm to BI,
  `report.control` could print `control: treatment` above pair blocks reading
  "treatment vs control" (the DEC-1 header lie, restored), and
  `report.srm.culprit` could name a nonexistent arm on a GREEN gate. Any future
  key added to a rendered surface owes the same.
- **The gate pins every LIST's length, because a per-item assertion cannot see a
  doubled or filtered list.** Deleting DEC-2's `role == "vs_control"` filter from
  `dispatch` — the entire content of D7 — left all 27 tests green (12 messages
  instead of 6); so did `treatment_pairs + treatment_pairs` (18 verdicts instead
  of 12). The four-arm verdict lists are compared as a PREFIX, which is also the
  only thing anywhere that pins DEC-2's ordering rule.
- **The cockpit is a RELATION to the report payload, not a document.**
  `build_explore_payload` returns `dict(report_payload)` plus one `explore` key,
  so capturing `explore["explore"]` captures the one subtree M14 never touches —
  and a `ship_decisions` filter re-added in `tuning/payload.py`, which the rules
  above forbid in italics, passed the whole gate while every arm-vs-arm card
  vanished from Review mode. The capture records the PASS-THROUGH (which report
  keys arrived intact) and the cockpit's own verdict list. Third instance of the
  DEC-4 lesson: explore is the surface whose behaviour deletions survive.
- **A capture is only coverage if something READS it.** The four-arm half captured
  seven surfaces and compared three; `report`/`notify`/`explore`/`_ab_experiments`
  were dead weight in a 1 MB fixture, hiding α = 0.5 on every four-arm
  notification and a reverted `guardrail_regressed` scope. A test now asserts the
  capture's key set equals the compared set.
- **A gate must run the CONFIGURATION its claim is about.** §0.2 point 1 is stated
  about `benjamini_hochberg`/`holm`, and the fixtures took the default
  `bonferroni` — where the family is resolved at COMPUTE time and no read-time
  family exists at all, so the claim was measured exactly where it is trivially
  true (and both read-time caveats were unreachable, which is why every golden
  verdict carries `caveats: []`). There is a `four_arm_bh` capture now.
- **"Both inside the budget" is not "the column did not move."** At 300 A/A
  iterations the two arm counts' FPRs differed by 2.4 σ on nothing but the draw
  and crossed the budget, so the gate reported an inflated instrument for a
  correct engine. The assertion is `|Δ| < 3σ_diff` with `σ_diff = √2·√(α(1−α)/N)`
  — two different placebo pools carry two variances — at N = 1000.
- **A one-character arm name makes every substring assertion a tautology.**
  `"c" in text` is true of `"conversion"` and of `"control"`, so a message reading
  "Leader on arpu: control" passed; and `context["metric"] in
  context["rollup_display"]` is satisfied by the formatter that interpolates it.
  Whole rendered STRINGS are compared now, and the fixture gives the two main
  metrics DIFFERENT leaders so a first-rollup implementation cannot look correct.
- **An exit-gate golden needs an explicit pre-commit exemption.**
  `check-added-large-files --maxkb=500` bites only at commit time (CI runs no
  pre-commit), so it would have ambushed whoever next REGENERATED the fixture,
  long after the PR that added it. The hook excludes
  `tests/e2e/fixtures/*.json`; the golden is also kept small on its own terms (SQL
  columns compared as digests, seven looks at four arms).
- **The four-arm fixture's leader is deliberately NOT the first declared
  treatment.** With them coincident, `0.8.0`'s dashboard headline and HEAD's
  leader agree by accident and DEC-4's fix becomes invisible to the gate.
- **A deliberate move is asserted with its DIRECTION, never merely tolerated.**
  The multi-arm A/A achieved MDE must GROW by ≈`√1.5` at four arms (measured
  1.20) with power falling and both FPRs still inside the same budget; the
  dashboard headline must move to the leader while the first treatment's own
  `0.8.0` number is still present on the page. A gate that only allowed these to
  differ could not tell either from a regression.
- **The A/A leg declares `correction: none`** so both arm counts score at α=0.05.
  Under the default divisor the four-arm cell sits at α/6, where 300 iterations
  resolve the FPR to ±2 hits and the verdict STRING becomes a coin flip.
- **m12's fail-soft dispatcher hides a broken test as happily as a broken
  channel.** Handing `channels_cfg` plain dicts instead of
  `NotificationChannelConfig` objects made every send fail at `cfg.model_dump()`,
  which m12 renders as one echo line and zero messages — a "successful" capture
  with an empty notification surface. The capture now asserts the echo is silent
  AND that something was received.
- **The pre-session brief's scaffold-parity check pointed at a path that does not
  exist** (`abkit/cli/assets/project/`): the scaffold is generated inline by
  `abkit/cli/commands/init.py`, which DOES differ from `v0.8.0` — one comment on
  the example `variants:` line. Inert (a YAML comment reaches no hash), and the
  scaffold leg proves it rather than assuming it. **A vacuous `git diff` check
  reads exactly like a passing one.**
- **The two limitations M14 recorded are decided, not open.** The calibration
  chip's pair-blindness stays DOCUMENTED — the real fix is an additive
  `_ab_aa_runs` contrast column compared inside `find_calibration`, with NULL
  meaning "written before `0.9.0`, warn rather than trust", which is a new
  persisted column plus a new gate rule in the WP whose posture is that nothing
  moves. The dashboard's missing SRM culprit stays a STRUCTURAL exception (its row
  has no cohort counts, and the `_ab_exposures` table `get_exposure_counts()`
  reads is only maintained in copy mode).

### M18 RO-1 facts an assistant must know (the readout snapshot)

- **`_ab_readouts`/`_ab_rollups` are `evaluate()` written down, never a second
  decision.** The snapshot at look `t` is `evaluate(rows with end_ts ≤ t)` over
  `readout_snapshot.readout_input_rows` — the ONE definition of the row set,
  which `notify.dispatch.load_experiment_readout` (and so MCP `get_readout`)
  now calls too. The rows are cut at the look in LOAD order, because that is
  what a live door hands `evaluate()`. `significant` comes from
  `readout.composed_significance_by_row`, which shares `_build_sig_map`; it is
  cutoff-local, so one call over all rows serves every look.
- **The parity test compares against an INDEPENDENT live call**, never against
  `look_records` — `tests/pipeline/test_readout_snapshot.py` rebuilds the row
  set from `load_results` + `split_declared_rows` itself. Its parity helper also
  returns the count of decisive verdicts and the test asserts it is non-zero: a
  first fixture at 90 units per arm was all INCONCLUSIVE ("insufficient data"),
  and field-for-field parity over one word proves little.
- **What a run rewrites is decided from PERSISTED state** (RO-1(c)): a stored
  `readout_config_id` that differs, or an empty snapshot ⇒ whole rewrite
  (insert, then delete the experiment's rows with an older `computed_at`);
  otherwise re-evaluate from `L0`, the earliest look whose digest moved,
  appeared or vanished; nothing moved ⇒ nothing written. The rollup rows carry
  the digest and are written AFTER the readouts — the commit marker, so a crash
  between the two inserts re-evaluates.
- **The digest is CUMULATIVE** (`count|max(created_at)` over every
  `_ab_results` row with `end_ts ≤` the look) — an as-built strengthening of
  the design's per-`end_ts` digest. An orphaned series whose cutoffs are not
  snapshot looks (another cadence) still feeds the orphaned-series warning at
  every later look; a digest over each look's own rows misses both its insert
  and its `abk clean`. Pinned by
  `test_a_row_between_looks_still_moves_the_later_looks`. (Attributing each row
  to the NEXT look instead is equivalent under "re-evaluate from the minimum" —
  a mutation probe of that shape stays green, correctly.)
- **`readout_config_id` is composed ONLY in `readout_snapshot.readout_config_id`**
  (the m9 `state_series_key` lesson) and covers ORDER — a treatment reorder
  under `vs_control` keeps the pair set but moves the verdict order and the
  rollup tie-break. `READOUT_VERSION` (in `readout.py`) covers a change to the
  decision code itself: **bump it in any PR that changes what `evaluate()`
  answers** — a rationale string included — or the snapshot keeps the old
  answer until something else moves. The roster gate at the bottom of the test
  file AST-walks `readout.py` for attributes read off config-holding names and
  fails on one it has not classified; it is proven to bite on a hostile source.
- **The driver gained a readout-only path** (`--steps readout`): lock, catalog
  upsert, READOUT, release — no cohort, no SRM — and the `COMPUTE not in steps`
  early return falls through to READOUT when selected. READOUT is
  experiment-level under `--metric` (a BH family spans metrics). A run that
  reaches COMPUTE without the step appends `READOUT_SKIPPED_NOTE` to
  `outcome.warnings` (the channel that reaches the terminal). A READOUT failure
  fails the run — deliberately not fail-soft (RO-1(f)).
- **`readout_snapshot_state` reads BOTH tables, and the rollups alone were the
  review's reproduced hole.** A whole rewrite overwrites EVERY rollup key
  whenever the main metrics stay, while readout grains that left the declared
  set (a narrowed `contrasts`, a dropped secondary/guardrail) are superseded by
  nothing and go only through the rewrite's delete — so a run that died before
  that delete left rollups reading current and the dropped pair's rows under the
  old identity forever (both review lenses found it independently). The state
  now also takes `DISTINCT (end_ts, readout_config_id)` from `_ab_readouts`: a
  foreign identity forces a rewrite, and a readouts-only look (a write that died
  between the inserts) reads as moved, or vanished. A look whose rollup rows
  disagree reads as moved too.
- **`READOUT_VERSION` must also move for decision code OUTSIDE `readout.py`** —
  `stats.correction.composed_significance`, `stats.power`'s MDE solvers, the
  methods' `ParamSpec` defaults `pair_mde` reads. A method's own numbers are
  covered by its `ALGORITHM_VERSION` (it reaches `method_config_id`).
- **The roster gate DERIVES config-holding names** (parameters annotated with a
  config type, then loop/comprehension targets and assigned collections to a
  fixpoint) and reports full attribute chains, `getattr`, and a config passed to
  a function another module defines. Its first draft matched `Name.attr` over a
  fixed name list, and the review walked five bypasses past it
  (`experiment.readout.new_knob`, `project.statistics.alpha`,
  `getattr(experiment, …)`, a new parameter name, nested params). Every
  classification in `COVERED` must name an `IDENTITY_CASES` entry that moves
  the id (or say `exempt:`), so classifying without hashing fails too.


### M18 RO-4 facts an assistant must know (the exit gate)

- **`tests/e2e/_m18_baseline.py` runs UNCHANGED in a `v0.10.2` worktree** and
  reuses `_m14_baseline` (byte-identical at both ends). Regenerate
  `fixtures/readout_golden_0_10_2.json` ONLY from the release (the recipe is in
  the module docstring). A capture key that grows past a few hundred kB gets a
  SUMMARY (discrete-key digest + per-group counts and float sums), never a
  dropped key.
- **`tests/_helpers/readout_parity.py` is the one persisted-vs-live
  comparison**, shared by the RO-1 unit file and the gate. It checks EVERY row
  (series id, both roles, composed significance), not only the main metric's —
  a guardrail row passed with any `method_config_id` before.
- **A fixture constant is a column nobody tests.** Equal arms made SRM `False` /
  `1.0` at every look of every fixture, so a snapshot writing constants passed;
  the gate's SRM fixture enrolls late arrivals BETWEEN two runs (at daily
  cadence a look's gate is the cohort as of the run that computed it).
- **`FINAL` hides a delete that never ran** whenever the rewrite keeps every
  key. `clickhouse_driver` drops a `datetime` parameter's fraction, so a
  `computed_at < %(c)s` delete compared against the truncated second and,
  within one second, removed nothing — real, fixed in
  `database/clickhouse_manager._bind`. Any new delete or filter on a version stamp is
  covered by that binding; a test of one must pin both writes inside one second
  and count physical rows (`test_first_run_clickhouse.py`'s RO-4 leg).
- **"Equals a fresh rewrite" is only an oracle for the INCREMENTAL path.** Four
  of the staleness scenarios rewrite, which is the oracle's own path; each
  scenario asserts its mode and that a decision field (not the digest) moved.
