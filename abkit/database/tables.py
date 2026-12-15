"""
Internal table models for abkit — the greenfield ``_ab_*`` schema.

Founding decision (CLAUDE.md / architecture.md §6): storage is GREENFIELD.
The legacy ``marts.*`` layout is reference only; these schemas are designed
from the decision logic and the specs:

- ``_ab_experiments`` — experiment catalog (informational)
- ``_ab_exposures``   — OPTIONAL per-unit assignment cohort copy, populated
  only under ``assignment.cohort_copy.enabled`` (M8); read-only for compute
- ``_ab_unit_state``  — cumulative per-unit day-bucketed moments (the
  scalability seam; cumulative-intervals.md §5.2/§5.3/§6.4)
- ``_ab_results``     — the BI contract (data-contract-and-reporting.md §2)
- ``_ab_aa_runs``     — A/A validation audit trail (written by ``abk validate``, M4)
- ``_ab_tasks``       — run locks + idempotency

Sizing note: string primary-key columns carry ``max_length`` so composite keys
fit MySQL InnoDB's 3072-byte index cap (utf8mb4 = 4 bytes/char). The config
validator enforces the same bounds on names (experiment/metric <= 128 chars,
variant names <= 64).
"""

from abkit.core.models import ColumnDefinition, TableModel

#: Length bounds mirrored by the config validator.
MAX_EXPERIMENT_NAME_LENGTH = 128
MAX_METRIC_NAME_LENGTH = 128
MAX_VARIANT_NAME_LENGTH = 64


def get_experiments_table_model() -> TableModel:
    """``_ab_experiments`` — the experiment catalog.

    INFORMATIONAL ONLY (BI joins metric/experiment metadata from here — the
    one source of truth for descriptions; data-contract §2 note). Replaced on
    every run via the DELETE + INSERT upsert pattern.

    Primary Key: (experiment); Engine: MergeTree (upsert_record keeps it unique).
    """
    return TableModel(
        columns=[
            ColumnDefinition("experiment", "String", max_length=MAX_EXPERIMENT_NAME_LENGTH),
            ColumnDefinition("description", "Nullable(String)", nullable=True),
            ColumnDefinition("status", "String"),  # design|running|concluded|archived
            ColumnDefinition("is_actual", "Bool"),
            # The RESOLVED window edges in naive UTC — the same frame as
            # _ab_results.start_ts/end_ts, so a BI join lines up instead of
            # differing by the timezone offset (`timezone` below converts
            # back). horizon_ts is EXCLUSIVE; a `Date` here would silently
            # truncate a sub-day window (m10 D3).
            ColumnDefinition("start_ts", "DateTime64(3, 'UTC')"),
            ColumnDefinition("horizon_ts", "DateTime64(3, 'UTC')"),
            ColumnDefinition("unit_key", "String"),
            ColumnDefinition("cadence", "String"),  # canonical JSON: scalar or schedule
            ColumnDefinition("interval_anchor", "String"),  # midnight|start|an ISO instant
            ColumnDefinition("data_lag_seconds", "Int64"),
            ColumnDefinition("timezone", "String"),
            ColumnDefinition("variants", "String"),  # canonical JSON array, order = config
            # m14 DEC-1: the RESOLVED baseline arm — which arm every `effect`
            # in _ab_results is measured AGAINST. Nullable rather than
            # defaulted, and the reason is not style: `ensure_columns` refuses
            # a NOT-NULL/no-default addition (so an existing install would meet
            # a drop-and-recreate error on its first 0.9.0 run — m13 STAT-6),
            # and no literal default could be right, because the value is a
            # per-experiment variant name. NULL means exactly one thing: a row
            # written before 0.9.0, when the baseline was positional.
            ColumnDefinition(
                "control", "Nullable(String)", nullable=True, max_length=MAX_VARIANT_NAME_LENGTH
            ),
            ColumnDefinition("expected_split", "String"),  # canonical JSON object
            ColumnDefinition("alpha", "Nullable(Float64)", nullable=True),
            ColumnDefinition("correction", "Nullable(String)", nullable=True),
            # m13 STAT-1b: which family the persisted alphas were divided by.
            # Without it a BI join re-derives C(variants, 2) and lands on a
            # divisor no _ab_results row carries, and a narrowed family is
            # indistinguishable from an incomplete run. Added additively
            # (`ensure_columns`), so an existing install picks it up on the next
            # run rather than needing a recreate.
            # The DEFAULT is what makes "additively" true: the column is not
            # nullable, and `ensure_columns` REFUSES a NOT-NULL/no-default
            # addition — so without it an existing install met a hard
            # drop-and-recreate error on the first 0.8.0 run (m13 STAT-6).
            # `all_pairs` is also the factual family of every pre-0.8.0 row,
            # since the knob did not exist before it.
            # `max_length` is NOT decoration here: MySQL maps an unsized String
            # to TEXT, and MySQL rejects a literal DEFAULT on TEXT (error 1101),
            # so the fresh CREATE TABLE would fail outright. Sized ⇒ VARCHAR.
            ColumnDefinition(
                "contrasts", "String", default="all_pairs", max_length=32
            ),  # all_pairs|vs_control
            ColumnDefinition("sequential_enabled", "Bool"),
            ColumnDefinition("sequential_scheme", "String"),
            # m18 RO-3: the readout's experiment-level inputs, so BI can read
            # the rules a persisted verdict (`_ab_readouts`) was decided under.
            # All NULLABLE for the DEC-1 reason: `ensure_columns` refuses a
            # NOT-NULL/no-default addition, and NULL then means one thing — a
            # row written before 0.11.0. `guardrail_correction` is the
            # EFFECTIVE value (experiment → project), like `alpha`/`correction`.
            # Sized, because MySQL maps an unsized String to TEXT.
            ColumnDefinition("stabilization_days", "Nullable(Float64)", nullable=True),
            ColumnDefinition(
                "guardrail_policy", "Nullable(String)", nullable=True, max_length=16
            ),  # block|warn
            ColumnDefinition(
                "guardrail_correction", "Nullable(String)", nullable=True, max_length=16
            ),  # inherit|none
            # The OTHER metrics' tier (0.14.7), effective like the one above;
            # NULL = a row written before the knob existed (it behaved as inherit).
            ColumnDefinition(
                "secondary_correction", "Nullable(String)", nullable=True, max_length=16
            ),  # inherit|none
            # The identity those inputs hash to (readout_snapshot.readout_config_id).
            # The catalog is upserted on EVERY run, the snapshot only by the
            # `readout` step — so after a run without it (or with it failing)
            # the columns above describe rules `_ab_readouts` was not decided
            # under. Equal to `_ab_readouts.readout_config_id` ⇔ the persisted
            # verdicts follow the rules shown here.
            ColumnDefinition("readout_config_id", "Nullable(String)", nullable=True, max_length=64),
            # canonical JSON summary; per comparison since RO-3 also
            # `desired_direction` and `min_effect` (a second grain as columns)
            ColumnDefinition("comparisons", "String"),
            ColumnDefinition("path", "String"),  # experiments/<name>.yml
            ColumnDefinition("tags", "String"),  # canonical JSON array
            # Who runs it and which launch it is in the assigning system (0.14.11),
            # so a reader outside abkit can filter by owner and join a result to its
            # launch. NULL = undeclared, or a row written before the columns existed.
            ColumnDefinition("owner", "Nullable(String)", nullable=True, max_length=128),
            ColumnDefinition("external_id", "Nullable(String)", nullable=True, max_length=128),
            ColumnDefinition("created_at", "DateTime64(3, 'UTC')"),
            ColumnDefinition("updated_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["experiment"],
        engine="MergeTree",
        order_by=["experiment"],
    )


def get_exposures_table_model() -> TableModel:
    """``_ab_exposures`` — the OPTIONAL persisted per-unit assignment cohort copy.

    Populated only under ``assignment.cohort_copy.enabled`` (M8), and then
    incrementally — watermark resume + grid-anchored closed-interval batches,
    append-only (``insert_exposures_incremental``), never a whole-table reload
    on a routine run (``--resync-cohort`` is the one exception). By default
    (no-copy) this table is never created: metric SQL joins a live dedup
    subquery over the assignment SQL instead (the ``ab_cohort_source``
    builtin). READ-ONLY for compute: abkit never writes back into it from the
    pipeline and never randomizes.

    Primary Key: (experiment, unit_id); Engine: ReplacingMergeTree(loaded_at)
    so a re-load self-heals duplicates on ClickHouse; SQL backends get the
    version-aware LWW upsert.
    """
    return TableModel(
        columns=[
            ColumnDefinition("experiment", "String", max_length=MAX_EXPERIMENT_NAME_LENGTH),
            ColumnDefinition("unit_id", "String", max_length=255),
            ColumnDefinition("variant", "String", max_length=MAX_VARIANT_NAME_LENGTH),
            ColumnDefinition("exposure_ts", "DateTime64(3, 'UTC')"),
            ColumnDefinition("stratum", "Nullable(String)", nullable=True),
            ColumnDefinition("loaded_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["experiment", "unit_id"],
        engine="ReplacingMergeTree(loaded_at)",
        order_by=["experiment", "unit_id"],
        version_column="loaded_at",
    )


def get_unit_state_table_model() -> TableModel:
    """``_ab_unit_state`` — cumulative per-unit moments, day-bucketed.

    The scalability seam (cumulative-intervals.md §4/§6.4). v1 is a thin
    materialization: the read path stays recompute; the schema, cardinality
    key, and idempotency invariant are locked NOW because the corruption is
    silent until v2 flips the read path (§5.2).

    - Keyed per (source_table, column_set_id, unit_id, day) — NOT per
      (experiment, metric) — so co-located metrics sharing a fact source share
      one set of per-unit moments (§5.3). ``column_set_id`` identifies the
      column-role set (see ``internal_tables/_unit_state.compute_column_set_id``).
    - ``day``-bucketed: sub-day cutoffs read closed-day state + a current-day
      tail fact-scan; the state stage advances only at day close (§6.4).
    - Replace-not-sum (§5.2): ``ReplacingMergeTree(version)`` on ClickHouse,
      version-aware LWW upsert on SQL backends. Running the state stage twice
      for one day leaves aggregates unchanged (the twice-run invariant test).
    - Plain Float64 moments, deliberately NOT AggregateFunction states: they
      must round-trip through PG/MySQL, and v2's Python accumulator reads
      moments, not CH agg states (plan R2).

    Moment columns cover the closed-form method families (§3): mean/t-test
    {n, Σx, Σx²}, CUPED co-moments {Σc, Σc², Σxc}, ratio {Σd, Σd², Σxd}.
    Unused moments stay 0 for a given column set.
    """
    return TableModel(
        columns=[
            ColumnDefinition("source_table", "String", max_length=128),
            ColumnDefinition("column_set_id", "String", max_length=64),
            ColumnDefinition("unit_id", "String", max_length=255),
            ColumnDefinition("day", "Date"),
            ColumnDefinition("n", "UInt64"),
            ColumnDefinition("sum_value", "Float64", default="0"),
            ColumnDefinition("sum_value_sq", "Float64", default="0"),
            ColumnDefinition("sum_cov", "Float64", default="0"),
            ColumnDefinition("sum_cov_sq", "Float64", default="0"),
            ColumnDefinition("sum_value_cov", "Float64", default="0"),
            ColumnDefinition("sum_denominator", "Float64", default="0"),
            ColumnDefinition("sum_denominator_sq", "Float64", default="0"),
            ColumnDefinition("sum_value_denominator", "Float64", default="0"),
            ColumnDefinition("version", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["source_table", "column_set_id", "unit_id", "day"],
        engine="ReplacingMergeTree(version)",
        order_by=["source_table", "column_set_id", "unit_id", "day"],
        version_column="version",
    )


def get_results_table_model() -> TableModel:
    """``_ab_results`` — the clean BI contract (data-contract §2).

    One row per (experiment, metric, variant-pair, method_config_id, end_ts).
    ``end_ts`` is the canonical cutoff key (UTC, EXCLUSIVE half-open window).
    The derived ``start_date``/``end_date`` ``Date`` columns were REMOVED in
    m10 WP3 — nothing read them, and they are reconstructable from the
    instants: the calendar day a cutoff *covers* is ``end_ts`` minus one
    microsecond, read in the EXPERIMENT timezone (a naive ``toDate(end_ts)``
    takes the UTC date of an exclusive edge and misdates every non-UTC
    experiment by a day). See docs/reference/internal-tables.md for the
    per-dialect recipe. Idempotency is last-writer-wins on the PK via the
    strictly-monotonic ``created_at`` version (quorum must-fix); BI dedup
    reads use argMax/LIMIT 1 BY, internal reads use FINAL.

    Test columns are Nullable: ``insufficient_data`` rows are written with
    inference withheld (counts and SRM stay visible — cumulative-intervals
    §6.1.4). ``warnings``/``diagnostics`` are canonical-JSON payloads carrying
    the human-readable failure signal (θ, boot_mean, H5 zero-denominator
    explanations) — data-contract §2 as amended in this WP (plan R7).
    """
    return TableModel(
        columns=[
            # identity
            ColumnDefinition("experiment", "String", max_length=MAX_EXPERIMENT_NAME_LENGTH),
            ColumnDefinition("metric", "String", max_length=MAX_METRIC_NAME_LENGTH),
            ColumnDefinition("is_main_metric", "Bool"),
            ColumnDefinition("is_guardrail", "Bool"),
            ColumnDefinition("method_name", "String"),
            ColumnDefinition("method_params", "String"),  # THE canonical JSON string
            ColumnDefinition("method_config_id", "String", max_length=64),
            ColumnDefinition("name_1", "String", max_length=MAX_VARIANT_NAME_LENGTH),
            ColumnDefinition("name_2", "String", max_length=MAX_VARIANT_NAME_LENGTH),
            # window (cumulative-intervals §6.3)
            ColumnDefinition("start_ts", "DateTime64(3, 'UTC')"),
            ColumnDefinition("end_ts", "DateTime64(3, 'UTC')"),  # EXCLUSIVE
            ColumnDefinition("window_seconds", "Int64"),
            ColumnDefinition("elapsed_days", "Float64"),  # fractional; chart x-axis
            # per-arm
            ColumnDefinition("value_1", "Nullable(Float64)", nullable=True),
            ColumnDefinition("value_2", "Nullable(Float64)", nullable=True),
            ColumnDefinition("std_1", "Nullable(Float64)", nullable=True),
            ColumnDefinition("std_2", "Nullable(Float64)", nullable=True),
            ColumnDefinition("cov_value_1", "Nullable(Float64)", nullable=True),
            ColumnDefinition("cov_value_2", "Nullable(Float64)", nullable=True),
            # CUPED covariate moments (M9 WP1): with cov_value_i these complete
            # the per-arm covariate SufficientStats, making cuped-t-test
            # reconstructible from a persisted row (Tier-E in explore, M9 WP2).
            # NULL for every non-CUPED method and for pre-migration rows.
            ColumnDefinition("cov_std_1", "Nullable(Float64)", nullable=True),
            ColumnDefinition("cov_std_2", "Nullable(Float64)", nullable=True),
            ColumnDefinition("corr_coef_1", "Nullable(Float64)", nullable=True),
            ColumnDefinition("corr_coef_2", "Nullable(Float64)", nullable=True),
            ColumnDefinition("size_1", "UInt64"),
            ColumnDefinition("size_2", "UInt64"),
            # test (Nullable: withheld under insufficient_data demotion)
            ColumnDefinition("alpha", "Float64"),  # effective, post-correction
            ColumnDefinition("pvalue", "Nullable(Float64)", nullable=True),
            ColumnDefinition("effect", "Nullable(Float64)", nullable=True),
            ColumnDefinition("left_bound", "Nullable(Float64)", nullable=True),
            ColumnDefinition("right_bound", "Nullable(Float64)", nullable=True),
            ColumnDefinition("ci_length", "Nullable(Float64)", nullable=True),
            ColumnDefinition("reject", "Nullable(Bool)", nullable=True),
            ColumnDefinition("mde_1", "Nullable(Float64)", nullable=True),
            ColumnDefinition("mde_2", "Nullable(Float64)", nullable=True),
            # integrity
            ColumnDefinition("srm_flag", "Bool"),
            ColumnDefinition("srm_pvalue", "Nullable(Float64)", nullable=True),
            ColumnDefinition("decision_blocked", "Bool"),
            ColumnDefinition("insufficient_data", "Bool"),
            # sequence
            ColumnDefinition("ci_kind", "String"),  # fixed | always_valid
            ColumnDefinition("is_horizon", "Bool"),
            # diagnostics (plan R7 — spec amended in this WP)
            ColumnDefinition("warnings", "Nullable(String)", nullable=True),  # JSON array
            ColumnDefinition("diagnostics", "Nullable(String)", nullable=True),  # JSON object
            # provenance
            ColumnDefinition("metric_query", "String"),
            ColumnDefinition("metric_rendered_query", "String"),
            ColumnDefinition("watermark_ts", "DateTime64(3, 'UTC')"),
            ColumnDefinition("created_at", "DateTime64(3, 'UTC')"),  # strictly-monotonic LWW
        ],
        primary_key=["experiment", "metric", "name_1", "name_2", "method_config_id", "end_ts"],
        engine="ReplacingMergeTree(created_at)",
        order_by=["experiment", "metric", "name_1", "name_2", "method_config_id", "end_ts"],
        version_column="created_at",
    )


def get_aa_runs_table_model() -> TableModel:
    """``_ab_aa_runs`` — the A/A validation audit trail.

    Written by ``abk validate`` (M4): one row per scored (experiment, metric,
    method) cell — empirical FPR vs nominal alpha, honest cumulative-peeking
    FPR over the actual cadence grid, power / achieved-MDE under injected
    effects, CI coverage, effect-exaggeration-at-stop, and the plain-language
    verdict. An audit trail: informational, never read by the run pipeline,
    deliberately NOT pruned by ``abk clean`` (aa-false-positive-matrix.md).
    The M4 work package may extend the payload before the first release.
    """
    return TableModel(
        columns=[
            ColumnDefinition("experiment", "String", max_length=MAX_EXPERIMENT_NAME_LENGTH),
            ColumnDefinition("run_id", "String", max_length=64),
            ColumnDefinition("metric", "String"),
            ColumnDefinition("method_name", "String"),
            ColumnDefinition("method_params", "String"),  # canonical JSON
            ColumnDefinition("method_config_id", "String"),
            ColumnDefinition("mode", "String"),  # fpr | power | mde
            ColumnDefinition("iterations", "Int32"),
            ColumnDefinition("alpha", "Float64"),
            ColumnDefinition("injected_effect", "Nullable(Float64)", nullable=True),
            ColumnDefinition("fpr", "Nullable(Float64)", nullable=True),
            ColumnDefinition("peeking_fpr", "Nullable(Float64)", nullable=True),
            ColumnDefinition("power", "Nullable(Float64)", nullable=True),
            ColumnDefinition("achieved_mde", "Nullable(Float64)", nullable=True),
            ColumnDefinition("coverage", "Nullable(Float64)", nullable=True),
            ColumnDefinition("effect_exaggeration", "Nullable(Float64)", nullable=True),
            # M5 D8: the always-valid sequential column, side-by-side with the fixed
            # measurements above (aa-false-positive-matrix.md; m5-implementation-plan §WP2).
            ColumnDefinition("tau2", "Nullable(Float64)", nullable=True),  # frozen mixture variance
            ColumnDefinition("fpr_sequential", "Nullable(Float64)", nullable=True),
            ColumnDefinition("peeking_fpr_sequential", "Nullable(Float64)", nullable=True),
            ColumnDefinition("power_sequential", "Nullable(Float64)", nullable=True),
            ColumnDefinition("coverage_sequential", "Nullable(Float64)", nullable=True),
            ColumnDefinition("effect_exaggeration_sequential", "Nullable(Float64)", nullable=True),
            ColumnDefinition("ci_width", "Nullable(Float64)", nullable=True),  # fixed horizon width
            ColumnDefinition("ci_width_sequential", "Nullable(Float64)", nullable=True),
            ColumnDefinition("verdict", "String"),
            ColumnDefinition("details", "String"),  # canonical JSON
            ColumnDefinition("status", "String"),  # success | failed
            ColumnDefinition("error_message", "Nullable(String)", nullable=True),
            ColumnDefinition("created_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["experiment", "run_id"],
        engine="ReplacingMergeTree(created_at)",
        order_by=["experiment", "run_id"],
        version_column="created_at",
    )


def get_tasks_table_model() -> TableModel:
    """``_ab_tasks`` — run locks + idempotency.

    Primary Key: (experiment, scope, process_type). ``scope`` is the lock
    grain: ``"pipeline"`` for the whole-experiment lock; the key shape
    reserves per-metric locks (scope = metric name) for later parallelism
    (cumulative-intervals §5.7). ``locked_by`` is the owner token
    (host:pid:nonce) — required by the ClickHouse advisory claim read-back.

    Deliberately drops detectkit's resume-cursor (``last_processed_timestamp``)
    and alerting columns: an experiment is a finite re-runnable recomputation,
    not a resumed cursor (§7) — the planner anti-join replaces the cursor.

    Engine: plain MergeTree; uniqueness is maintained by the lock protocol
    (atomic claim / sync upsert_record), not by a version merge.
    """
    return TableModel(
        columns=[
            ColumnDefinition("experiment", "String", max_length=MAX_EXPERIMENT_NAME_LENGTH),
            ColumnDefinition("scope", "String", max_length=MAX_METRIC_NAME_LENGTH),
            ColumnDefinition("process_type", "String", max_length=32),
            ColumnDefinition("status", "String"),  # running | completed | failed
            ColumnDefinition("started_at", "DateTime64(3, 'UTC')"),
            ColumnDefinition("updated_at", "DateTime64(3, 'UTC')"),
            ColumnDefinition("locked_by", "String"),
            ColumnDefinition("error_message", "Nullable(String)", nullable=True),
            ColumnDefinition("timeout_seconds", "Int32"),
        ],
        primary_key=["experiment", "scope", "process_type"],
        engine="MergeTree",
        order_by=["experiment", "scope", "process_type"],
    )


def get_notify_states_table_model() -> TableModel:
    """``_ab_notify_states`` — what each comparison last ANNOUNCED (m12 NTF-3).

    One row per FULL comparison identity — ``(experiment, metric, name_1,
    name_2, method_config_id)`` — so a re-tuned comparison starts a fresh dedup
    track instead of inheriting the old method's announcement history.

    ``last_verdict``, ``last_srm_flag`` and ``last_rollup`` together are the
    dedup signature: the verdict word alone is not enough, because a pair that
    was already INCONCLUSIVE (pre-horizon — the common case early in an
    experiment) and then breaks its sample-ratio gate keeps the SAME word while
    becoming a genuinely new, urgent fact. Comparing the pair means the SRM
    notification NTF-2 built cannot be swallowed by NTF-3's dedup.

    ``last_rollup`` (m14 DEC-4, additive and NULLABLE — NULL means a row
    written before `0.9.0`) is the same argument one arm-count up: at three
    arms the leader can flip from B to C with every verdict word unchanged, and
    the decision would go unannounced. It cannot move a two-arm project, where
    both halves of the rollup identity are functions of the verdict word.

    ``last_notified_at`` is stamped only when a channel actually ACCEPTED the
    message (see ``notify/dispatch.py``): recording an announcement nobody
    received would lose the flip permanently. detectkit's
    ``last_recovery_sent`` is deliberately absent — abkit has no recovery
    concept (a verdict flipping back is just another flip).

    Engine ``ReplacingMergeTree(updated_at)``; written through the generic
    ``upsert_record``, so a stale duplicate cannot outlive a merge.
    """
    return TableModel(
        columns=[
            ColumnDefinition("experiment", "String", max_length=MAX_EXPERIMENT_NAME_LENGTH),
            ColumnDefinition("metric", "String", max_length=MAX_METRIC_NAME_LENGTH),
            ColumnDefinition("name_1", "String", max_length=MAX_VARIANT_NAME_LENGTH),
            ColumnDefinition("name_2", "String", max_length=MAX_VARIANT_NAME_LENGTH),
            ColumnDefinition("method_config_id", "String", max_length=64),
            ColumnDefinition("last_verdict", "Nullable(String)", nullable=True),
            ColumnDefinition("last_srm_flag", "Bool"),
            ColumnDefinition("last_rollup", "Nullable(String)", nullable=True),
            ColumnDefinition("last_notified_at", "Nullable(DateTime64(3, 'UTC'))", nullable=True),
            ColumnDefinition("notify_count", "Int32"),
            ColumnDefinition("updated_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["experiment", "metric", "name_1", "name_2", "method_config_id"],
        engine="ReplacingMergeTree(updated_at)",
        order_by=["experiment", "metric", "name_1", "name_2", "method_config_id"],
        version_column="updated_at",
    )


#: The three stamps every readout-snapshot row carries (m18 §0.4(2)). A
#: consumer that cannot call abkit tells a snapshot computed under another
#: configuration (``readout_config_id``) or by another release
#: (``abkit_version``) from the current one; ``computed_at`` is ONE value per
#: write, shared by every row it wrote, and is the ReplacingMergeTree version.
def _snapshot_stamps() -> list[ColumnDefinition]:
    return [
        ColumnDefinition("readout_config_id", "String", max_length=64),
        ColumnDefinition("abkit_version", "String", max_length=32),
        ColumnDefinition("computed_at", "DateTime64(3, 'UTC')"),
    ]


def get_readouts_table_model() -> TableModel:
    """``_ab_readouts`` — abkit's decision per comparison × declared pair × look (m18 RO-1).

    The readout ``readout.evaluate()`` issues over the rows with ``end_ts ≤``
    the look, persisted so a consumer that only reads the warehouse shows the
    product's decision instead of re-deriving one from p-values. A SNAPSHOT,
    not an archive (m18 D1): ``abk run`` rewrites every look whose inputs or
    configuration moved, so a row never describes a configuration that is no
    longer the experiment's.

    Every comparison gets a row (D3), main or not; the verdict columns are
    filled for MAIN comparisons only and ``guardrail_regressed`` for guardrails
    only. Numbers already on ``_ab_results`` (effect, bounds, p, alpha) are not
    copied: ``(experiment, metric, name_1, name_2, method_config_id, end_ts)``
    joins exactly, and a second copy is a second thing to keep equal.

    ``significant`` is the COMPOSED decision after the read-time family
    (BH/Holm) — NULL when the row is absent at this look or not informative.
    ``_ab_results.reject`` stays the PRE-family flag (m13 D12).
    """
    return TableModel(
        columns=[
            ColumnDefinition("experiment", "String", max_length=MAX_EXPERIMENT_NAME_LENGTH),
            ColumnDefinition("metric", "String", max_length=MAX_METRIC_NAME_LENGTH),
            ColumnDefinition("name_1", "String", max_length=MAX_VARIANT_NAME_LENGTH),
            ColumnDefinition("name_2", "String", max_length=MAX_VARIANT_NAME_LENGTH),
            ColumnDefinition("end_ts", "DateTime64(3, 'UTC')"),  # the LOOK, = _ab_results.end_ts
            ColumnDefinition("method_config_id", "String", max_length=64),
            ColumnDefinition(
                "comparison_role", "String", max_length=16
            ),  # main|secondary|guardrail
            ColumnDefinition("pair_role", "String", max_length=16),  # vs_control|treatment_pair
            ColumnDefinition("significant", "Nullable(Bool)", nullable=True),
            # main comparisons only
            ColumnDefinition("verdict", "Nullable(String)", nullable=True, max_length=16),
            ColumnDefinition("verdict_end_ts", "Nullable(DateTime64(3, 'UTC'))", nullable=True),
            ColumnDefinition("judged", "Nullable(Bool)", nullable=True),
            ColumnDefinition("family_divergence", "Nullable(Bool)", nullable=True),
            ColumnDefinition("rationale", "Nullable(String)", nullable=True),  # JSON array
            ColumnDefinition("caveats", "Nullable(String)", nullable=True),  # JSON array
            ColumnDefinition("pair_mde", "Nullable(Float64)", nullable=True),
            ColumnDefinition("min_effect", "Nullable(Float64)", nullable=True),
            # guardrail comparisons only
            ColumnDefinition("guardrail_regressed", "Nullable(Bool)", nullable=True),
            *_snapshot_stamps(),
        ],
        primary_key=["experiment", "metric", "name_1", "name_2", "end_ts"],
        engine="ReplacingMergeTree(computed_at)",
        order_by=["experiment", "metric", "name_1", "name_2", "end_ts"],
        version_column="computed_at",
    )


def get_rollups_table_model() -> TableModel:
    """``_ab_rollups`` — one main metric's arm-level summary per look (m18 RO-1).

    ``MetricRollup`` verbatim (arrays as canonical JSON), plus the
    experiment-level readout fields DENORMALISED onto every main metric's row:
    ``srm_flag``/``srm_pvalue`` (the readout's SRM gate view, read off the
    rows' own stamps), ``leaders_agree`` and ``warnings``. Every experiment has
    a main metric, so every look has at least one row here.

    ``input_digest`` is what ``abk run`` compares to decide which looks to
    re-evaluate: ``count|max(created_at)`` over EVERY ``_ab_results`` row of
    the experiment with ``end_ts ≤`` this look (every method_config_id and
    pair). Cumulative on purpose: the readout at a look reads every earlier
    row, so a row deleted at an earlier look that is not itself a snapshot look
    (an orphaned series pruned by ``abk clean``) must still move it.
    """
    return TableModel(
        columns=[
            ColumnDefinition("experiment", "String", max_length=MAX_EXPERIMENT_NAME_LENGTH),
            ColumnDefinition("metric", "String", max_length=MAX_METRIC_NAME_LENGTH),
            ColumnDefinition("end_ts", "DateTime64(3, 'UTC')"),
            ColumnDefinition(
                "leader", "Nullable(String)", nullable=True, max_length=MAX_VARIANT_NAME_LENGTH
            ),
            ColumnDefinition("separation", "String", max_length=16),
            ColumnDefinition("indistinguishable", "String"),  # JSON array
            ColumnDefinition("losers", "String"),  # JSON array
            ColumnDefinition("guardrail_regressed", "String"),  # JSON array
            ColumnDefinition("rationale", "String"),  # JSON array
            ColumnDefinition("caveats", "String"),  # JSON array
            ColumnDefinition("srm_flag", "Bool"),
            ColumnDefinition("srm_pvalue", "Nullable(Float64)", nullable=True),
            ColumnDefinition("leaders_agree", "Nullable(Bool)", nullable=True),
            ColumnDefinition("warnings", "String"),  # JSON array
            ColumnDefinition("input_digest", "String", max_length=64),
            *_snapshot_stamps(),
        ],
        primary_key=["experiment", "metric", "end_ts"],
        engine="ReplacingMergeTree(computed_at)",
        order_by=["experiment", "metric", "end_ts"],
        version_column="computed_at",
    )


def get_cohort_looks_table_model() -> TableModel:
    """``_ab_cohort_looks`` — exposed units per arm and the SRM, as of each look (m18 RO-2).

    One row per experiment × complete look × declared arm. ``units`` counts the
    arm's units first exposed BEFORE the look's ``end_ts`` (the exclusive edge
    the metric windows use), read off the LIVE validated cohort in both cohort
    modes — never the persisted copy, which trails live by the open bucket +
    ``maturity_delay`` (the m8 rule: SRM measures the source).

    The look's SRM is denormalised onto every arm row: the chi-square test on
    that look's counts at daily-or-coarser cadence (``srm_kind = 'chi2'``,
    ``e_value`` NULL), the running anytime-valid e-process at sub-day
    (``'sequential_multinomial'``). **Descriptive, never a gate** (m18 D4):
    ``_ab_results.srm_flag`` is what blocks a verdict, and at daily cadence it
    tests the cohort through RUN time, not through the look — the two p-values
    differ at essentially every look by design.

    A snapshot like ``_ab_readouts``: every run rewrites every complete look,
    and a look or arm that left the grid is deleted.
    """
    return TableModel(
        columns=[
            ColumnDefinition("experiment", "String", max_length=MAX_EXPERIMENT_NAME_LENGTH),
            ColumnDefinition("end_ts", "DateTime64(3, 'UTC')"),  # the LOOK, = _ab_results.end_ts
            ColumnDefinition("variant", "String", max_length=MAX_VARIANT_NAME_LENGTH),
            ColumnDefinition("units", "UInt64"),
            ColumnDefinition("expected_share", "Float64"),
            ColumnDefinition("srm_kind", "String", max_length=32),
            ColumnDefinition("srm_pvalue", "Nullable(Float64)", nullable=True),
            ColumnDefinition("srm_flag", "Bool"),
            ColumnDefinition("e_value", "Nullable(Float64)", nullable=True),
            ColumnDefinition("abkit_version", "String", max_length=32),
            ColumnDefinition("computed_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["experiment", "end_ts", "variant"],
        engine="ReplacingMergeTree(computed_at)",
        order_by=["experiment", "end_ts", "variant"],
        version_column="computed_at",
    )


# Table names as constants
TABLE_EXPERIMENTS = "_ab_experiments"
TABLE_EXPOSURES = "_ab_exposures"
TABLE_UNIT_STATE = "_ab_unit_state"
TABLE_RESULTS = "_ab_results"
TABLE_AA_RUNS = "_ab_aa_runs"
TABLE_TASKS = "_ab_tasks"
TABLE_NOTIFY_STATES = "_ab_notify_states"
TABLE_READOUTS = "_ab_readouts"
TABLE_ROLLUPS = "_ab_rollups"
TABLE_COHORT_LOOKS = "_ab_cohort_looks"

# Map of table names to model factories
INTERNAL_TABLES = {
    TABLE_EXPERIMENTS: get_experiments_table_model,
    TABLE_EXPOSURES: get_exposures_table_model,
    TABLE_UNIT_STATE: get_unit_state_table_model,
    TABLE_RESULTS: get_results_table_model,
    TABLE_AA_RUNS: get_aa_runs_table_model,
    TABLE_TASKS: get_tasks_table_model,
    TABLE_NOTIFY_STATES: get_notify_states_table_model,
    TABLE_READOUTS: get_readouts_table_model,
    TABLE_ROLLUPS: get_rollups_table_model,
    TABLE_COHORT_LOOKS: get_cohort_looks_table_model,
}


# ── the platform's own tables (m17 D13, APP-5) ───────────────────────────────
#
# A SEPARATE registry, on purpose:
# - they are created only by `abk serve --enable-writes`, never by
#   `ensure_tables()` — a project that never hosts writes never grows them;
# - they stay out of EXPERIMENT_KEYED_TABLES, so `abk clean` never touches the
#   audit trail of the very action that ran it.

MAX_PROJECT_NAME_LENGTH = 128
MAX_IDENTITY_LENGTH = 320  # an email address, the longest a gateway sends


def get_jobs_table_model() -> TableModel:
    """``_ab_jobs`` — one row per hosted job, readable from any replica.

    ONE writer per job: every write comes from the replica that spawned it, on
    the job's pump thread, so "running" can never land after "done". Written
    through ``upsert_record`` (delete + insert), so neither PostgreSQL's
    overwrite-on-``<=`` nor ClickHouse's arbitrary pick among equal versions
    can resurrect a stale state (m17 review #9); readers still take the
    freshest ``updated_at`` for ClickHouse's pre-merge duplicates.

    ``outcome`` is the CLI's own per-experiment verdict, parsed from its
    ``::abk-result::`` line — ``locked`` included, which an exit code cannot
    say (a locked ``abk run`` exits 0).
    """
    return TableModel(
        columns=[
            ColumnDefinition("project", "String", max_length=MAX_PROJECT_NAME_LENGTH),
            ColumnDefinition("job_id", "String", max_length=32),
            ColumnDefinition("kind", "String", max_length=32),
            ColumnDefinition(
                "experiment",
                "Nullable(String)",
                nullable=True,
                max_length=MAX_EXPERIMENT_NAME_LENGTH,
            ),
            ColumnDefinition(
                "actor", "Nullable(String)", nullable=True, max_length=MAX_IDENTITY_LENGTH
            ),
            ColumnDefinition("via", "String", max_length=16),
            ColumnDefinition("status", "String", max_length=16),
            ColumnDefinition("outcome", "Nullable(String)", nullable=True, max_length=16),
            ColumnDefinition("results", "Nullable(String)", nullable=True),
            ColumnDefinition("returncode", "Nullable(Int32)", nullable=True),
            ColumnDefinition("label", "String"),
            ColumnDefinition("replica", "String", max_length=255),
            ColumnDefinition("log_tail", "Nullable(String)", nullable=True),
            ColumnDefinition("started_at", "DateTime64(3, 'UTC')"),
            ColumnDefinition("finished_at", "Nullable(DateTime64(3, 'UTC'))", nullable=True),
            ColumnDefinition("updated_at", "DateTime64(3, 'UTC')"),
        ],
        primary_key=["project", "job_id"],
        engine="ReplacingMergeTree(updated_at)",
        order_by=["project", "job_id"],
        version_column="updated_at",
    )


def get_audit_log_table_model() -> TableModel:
    """``_ab_audit_log`` — one row per write ATTEMPT: ok, denied or error.

    Append-only: an event is never rewritten, so it carries no version column.
    ``denied`` is a caller without an identity or without the role; a
    ``refused`` action (an unknown experiment, a busy pipeline) is the layer's
    own refusal. ``detail`` is JSON (a ``job_id``, a metric).
    """
    return TableModel(
        columns=[
            ColumnDefinition("event_id", "String", max_length=32),
            ColumnDefinition("project", "String", max_length=MAX_PROJECT_NAME_LENGTH),
            ColumnDefinition("at", "DateTime64(3, 'UTC')"),
            ColumnDefinition(
                "actor", "Nullable(String)", nullable=True, max_length=MAX_IDENTITY_LENGTH
            ),
            ColumnDefinition("via", "String", max_length=16),
            ColumnDefinition("action", "String", max_length=64),
            ColumnDefinition(
                "target",
                "Nullable(String)",
                nullable=True,
                max_length=MAX_EXPERIMENT_NAME_LENGTH,
            ),
            ColumnDefinition("outcome", "String", max_length=16),
            ColumnDefinition("error", "Nullable(String)", nullable=True),
            ColumnDefinition("detail", "Nullable(String)", nullable=True),
        ],
        primary_key=["event_id"],
        engine="MergeTree",
        order_by=["project", "at", "event_id"],
    )


TABLE_JOBS = "_ab_jobs"
TABLE_AUDIT_LOG = "_ab_audit_log"

#: Created only by ``abk serve --enable-writes`` (see the section comment).
PLATFORM_TABLES = {
    TABLE_JOBS: get_jobs_table_model,
    TABLE_AUDIT_LOG: get_audit_log_table_model,
}
