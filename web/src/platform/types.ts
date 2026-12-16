// The shapes the hosted web reads off /api/v1. The board, row, job and
// proposal shapes are the dashboard's own (../dashboard/payload.ts, the
// lockstep types); what is new here is what only this web asks for.

import type {
  AuditEvent,
  BootEntry,
  ExperimentRow,
  JobRecord,
  JobSnapshot,
  Me,
  PlatformConfig,
  PlatformSnapshot,
  PlatformSource,
  ProjectsReply,
  ProposalReply,
  RowRollup,
  RowVerdict,
  SpawnReply,
  UnlockPreview,
  CleanPreview,
} from '../dashboard/payload';

export type {
  AuditEvent,
  ExperimentRow,
  JobRecord,
  JobSnapshot,
  Me,
  PlatformConfig,
  PlatformSnapshot,
  PlatformSource,
  ProjectsReply,
  ProposalReply,
  RowRollup,
  RowVerdict,
  SpawnReply,
  UnlockPreview,
  CleanPreview,
};

/** How a comparison's effect reads: a fraction of the control, or in the
 * metric's own unit. `null` for a method without the parameter. */
export type TestType = 'relative' | 'absolute' | null;

export interface Comparison {
  metric: string;
  is_main_metric: boolean;
  is_guardrail?: boolean;
  test_type?: TestType;
  desired_direction?: 'increase' | 'decrease';
  /** false: the config never said which way is good (the default decided). */
  direction_declared?: boolean;
}

/** A board entry, plus the fields this web reads (all additive). */
export interface Entry extends Omit<BootEntry, 'comparisons'> {
  owner?: string | null;
  description?: string | null;
  /** the groups by their config names */
  control?: string;
  treatments?: string[];
  comparisons: Comparison[];
}

export interface Board {
  project: string;
  profile: string | null;
  version: string;
  initial_window: string;
  window_presets: string[];
  generated_at: number;
  experiments: Entry[];
  warnings?: string[];
}

/** `GET …/experiments/<e>` — the declaration. */
export interface Declaration {
  name: string;
  status: string;
  description: string | null;
  owner?: string | null;
  /** This launch's id in the assigning system (0.14.11); absent from an older server. */
  external_id?: string | null;
  tags: string[];
  unit_key: string;
  variants: string[];
  control: string;
  treatments: string[];
  expected_split: Record<string, number>;
  contrasts: string;
  declared_pairs: Array<[string, string]>;
  timezone: string;
  start: string;
  horizon: string;
  /** the look schedule: one segment per step size, `until_seconds` null on the last */
  cadence?: Array<{ every_seconds: number; until_seconds: number | null }>;
  sequential: boolean;
  alpha: number;
  correction: string;
  comparisons: Array<{
    metric: string;
    role: 'main' | 'guardrail' | 'secondary';
    method: string;
    params: Record<string, unknown>;
    effective_alpha: number | null;
    min_effect: number | null;
    desired_direction: 'increase' | 'decrease';
    direction_declared?: boolean;
  }>;
}

export interface SeriesPoint {
  end_ts: string;
  effect: number | null;
  left_bound: number | null;
  right_bound: number | null;
  pvalue: number | null;
  alpha: number | null;
  reject: boolean | null;
  value_1: number | null;
  value_2: number | null;
  size_1: number | null;
  size_2: number | null;
  insufficient_data: boolean | number | null;
  srm_flag: boolean | number | null;
  /** the look's smallest visible change (both arms' stored MDE), null when not computed */
  mde?: number | null;
  /** CUPED: each arm's covariate mean */
  cov_value_1?: number | null;
  cov_value_2?: number | null;
}

export interface SeriesReply {
  experiment: string;
  metric: string;
  pair: [string, string];
  method: string;
  points: SeriesPoint[];
  total_looks: number;
  truncated: boolean;
}

/** `get_results_overview`: one experiment's every comparison at its latest look. */
export interface ResultsPair {
  treatment: string;
  looks: number;
  end_ts?: string;
  effect?: number | null;
  left_bound?: number | null;
  right_bound?: number | null;
  pvalue?: number | null;
  alpha?: number | null;
  reject?: boolean | null;
  /** the family decision at the latest look; null = the look was not informative */
  significant?: boolean | null;
  ci_kind?: string | null;
  value_1?: number | null;
  value_2?: number | null;
  size_1?: number | null;
  size_2?: number | null;
  insufficient_data?: boolean | null;
  srm_flag?: boolean | null;
  verdict?: string | null;
  rationale?: string[];
  caveats?: string[];
  mde?: number | null;
  /** the method's own notes on the latest look (e.g. a weak CUPED covariate) */
  warnings?: string[];
  /** a safety metric only: did it get worse */
  regressed?: boolean | null;
}

export interface ResultsComparison {
  metric: string;
  description: string | null;
  metric_type: string | null;
  role: 'main' | 'guardrail' | 'secondary';
  desired_direction: 'increase' | 'decrease';
  direction_declared?: boolean;
  test_type: TestType;
  method: string;
  method_params: Record<string, unknown>;
  min_effect: number | null;
  correction: {
    scheme: string;
    raw_alpha: number;
    alpha: number;
    read_time: boolean;
    corrected: boolean;
    /** the experiment declared this tier uncorrected (absent on older servers) */
    opted_out?: boolean;
    family: number | null;
    divided_by: number | null;
  };
  pairs: ResultsPair[];
}

export interface ResultsReply {
  experiment: string;
  control: string;
  treatments: string[];
  computed: boolean;
  srm_flag: boolean | null;
  srm_pvalue: number | null;
  warnings: string[];
  comparisons: ResultsComparison[];
}

export interface TrafficReply {
  experiment: string;
  check: null | {
    forecast: { per_day?: number; total?: number; days?: number; note?: string; share?: number };
    share: number;
    status: 'no_looks' | 'too_early' | 'on_track' | 'behind' | 'ahead';
    words: string;
    day: number | null;
    expected: number | null;
    came: number | null;
    ratio: number | null;
  };
}

/** One persisted `_ab_aa_runs` cell (reporting/calibration.py `_matrix_row`). */
export interface CalibrationCell {
  metric: string | null;
  method: string | null;
  method_config_id: string | null;
  fpr: number | null;
  peeking_fpr: number | null;
  power: number | null;
  achieved_mde: number | null;
  coverage: number | null;
  alpha: number | null;
  budget: number | null;
  over_budget: boolean;
  recommended: boolean;
  rationale: string | null;
  iterations: number | null;
  injected_effect: number | null;
  peeking_fpr_sequential: number | null;
}

export interface CalibrationComparison {
  metric: string;
  state: 'uncalibrated' | 'calibrated' | 'alpha_mismatch';
  alpha: number;
  calibrated_alpha: number | null;
  fpr: number | null;
  peeking_fpr: number | null;
  peeking_fpr_sequential: number | null;
  budget: number | null;
  over_budget: boolean | null;
  runs: number;
  headline: string;
  method: string;
  method_config_id: string;
  checked_at: string | null;
  /** the cell the lookup matched; null when nothing matched at this alpha */
  cell: CalibrationCell | null;
  /** the latest check's OTHER methods on this metric */
  alternatives: CalibrationCell[];
}

export interface CalibrationReply {
  experiment: string;
  comparisons: CalibrationComparison[];
  family: {
    correction: string | null;
    fwer: number | null;
    fdr: number | null;
    budget: number | null;
    over_budget: boolean;
    n_metrics: number | null;
  } | null;
  caveats: string[];
}

export interface MetricSummary {
  name: string;
  type: string;
  description: string | null;
  tags: string[];
  unit_key: string | null;
  columns: Record<string, string>;
  planned_with: unknown;
  sql?: string | null;
}

export interface HistoryPair {
  treatment: string;
  end_ts: string;
  effect: number | null;
  left_bound: number | null;
  right_bound: number | null;
  pvalue: number | null;
  reject: boolean | null;
  insufficient_data: boolean | number | null;
  srm_flag: boolean | number | null;
  verdict: string | null;
}

export interface HistoryEntry {
  experiment: string;
  description: string | null;
  owner: string | null;
  tags: string[];
  status: string;
  start: string;
  horizon: string;
  control: string;
  role: 'main' | 'guardrail' | 'secondary';
  desired_direction: 'increase' | 'decrease';
  direction_declared?: boolean;
  test_type: TestType;
  pairs: HistoryPair[];
}

export interface MetricHistory {
  metric: MetricSummary;
  count: number;
  experiments: HistoryEntry[];
}

export interface AudienceSummary {
  name: string;
  description: string | null;
  owner: string | null;
  tags: string[];
  used_by: string[];
  sql?: string | null;
}

export interface AudienceList {
  count: number;
  audiences: AudienceSummary[];
  problems: string[];
}

export interface AudienceInflow {
  audience: string;
  timezone: string;
  start_day: string;
  end_day: string;
  units: number;
  days: Array<{ day: string; new: number; cumulative: number }>;
  new_per_day: number;
  note: string;
}

/** One slider stop: the run time at another target, the line's own solve (`plan.tradeoff_curve`). */
export interface PlanCurvePoint {
  mde: number;
  required_n_control: number | string | null;
  required_n_total: number | string | null;
  days: number | string | null;
  /** A batch forecast only: the people who must come for this target. */
  people_needed?: number | string | null;
}

export interface PlanComparison {
  metric: string;
  method?: string;
  /** a resampling method sized as its type's closed-form method (the ≈ lines) */
  sized_as?: string;
  role?: 'main' | 'secondary' | 'guardrail';
  /** the level this line is tested at, after the correction */
  alpha?: number | null;
  refused: string | null;
  test_type: string | null;
  target_mde: number | null;
  baseline: { kind: string; value: number | null; n: number | null; source: string } | null;
  required_n_control: number | string | null;
  required_n_total: number | string | null;
  fits_horizon: boolean | null;
  /** A batch forecast only: people who must come, and how many it falls short. */
  people_needed?: number | string | null;
  people_short?: number | string | null;
  runtime: {
    rate_control_per_day: number | null;
    rate_source: string | null;
    days_to_required_n: number | string | null;
    horizon_days: number | null;
    maturity_days?: number;
    inflow?: { cumulative_control: Array<number | null>; tail_rate_control: number | null; supply?: number | null; source: string } | null;
  } | null;
  notes: string[];
  curve?: PlanCurvePoint[];
}

export interface PlanMethodChoice {
  name: string;
  /** exact: a power formula; approx: sized as the type's default; none: not sized */
  sizing: 'exact' | 'approx' | 'none';
  default: boolean;
}

export interface MetricList {
  count: number;
  metrics: MetricSummary[];
  plan_methods?: Record<string, PlanMethodChoice[]>;
  plan_defaults?: { alpha: number; correction: string; secondary_correction: string };
}

export interface PlanReply {
  experiment: string;
  alpha?: { raw: number | null; main: number | null };
  power: number | null;
  variants: string[];
  start: string;
  horizon: string;
  horizon_days: number | null;
  comparisons: PlanComparison[];
  warnings: string[];
  draft?: { yaml: string; notes: string[] };
}

export interface ProposalList {
  mode: string;
  proposals: Array<{
    number: number;
    title: string | null;
    url: string | null;
    branch: string | null;
    created_at: string | null;
    draft: boolean;
  }>;
  next_cursor: string | null;
  note?: string;
}

export type { BootEntry };
