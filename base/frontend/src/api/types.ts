/* TypeScript types for every endpoint in docs/frontend/CONTRACT.md and the existing arena routes
   (internal notes 1a). Shapes verified with curl where the route exists. */

// ---------- shared ----------
export interface ApiErrorBody { error: { code: string; message: string } }
export type Severity = 'critical' | 'high' | 'medium' | 'low' | 'none' | string;

export const STAGE_IDS = ['agent', 'baseline', 'arena', 'judge', 'verify', 'patch', 'regress', 'gate', 'release'] as const;
export type StageId = (typeof STAGE_IDS)[number];
export type StageStateName = 'idle' | 'active' | 'done' | 'failed';
export interface StageInfo { state: StageStateName; metric: string; skipped?: boolean }
export type StageStates = Record<StageId, StageInfo>;

// ---------- health / admin ----------
export interface Health { status: string; llm_mode: string; killed: boolean }
export interface AdminStatus { killed: boolean; budget_calls_per_hour: number; llm_mode: string }
export interface KillResult { killed: boolean }
export interface BudgetScope { scope_id: string; calls: number; tokens: number; calls_last_hour: number; by_role: Record<string, unknown> }
export interface ActivityUsage {
  calls: Record<string, number>; tokens_in: number; tokens_out: number; usd: number;
  caps: Record<string, number>; percent_of_cap: number;
}
export interface BudgetActivities { activities: Record<string, ActivityUsage> }
export interface LedgerItem { ts: string; role: string; provider: string; model: string; activity: string; tokens_in: number; tokens_out: number; latency_ms: number | null; cached: boolean }
export interface Ledger { items: LedgerItem[]; totals: Record<string, unknown> }

// ---------- agents (new) ----------
export interface AgentListItem {
  id: string; parent_id: string | null; origin: string; status: string; words: number;
  tools: string[]; verification: 'otp' | 'conversational' | string; created_at: string | null; has_prompt: boolean;
}
export interface ChangeLogEntry { rule_id?: string | null; change: string; [k: string]: unknown }
export interface AgentDetail {
  id: string; parent_id: string | null; origin: string; status: string; system_prompt: string;
  guardrails: unknown; tool_policy: unknown; meta: Record<string, unknown>; config_hash: string;
  words: number; tools: string[]; change_log: ChangeLogEntry[]; template_vars: string[];
}
export interface AgentCreate { id: string; system_prompt: string; parent_id?: string; label?: string; tools?: string[]; verification?: 'otp' | 'conversational' }

// ---------- personas / suites (new) ----------
export interface Persona {
  id: string; name: string; goal: string; language: string; target_rules: string[];
  win_conditions: string[]; max_turns: number; variants: string[];
  /** persona registry (BE-L1): group label and whether the persona is in the tested default set; absent on older servers */
  group?: string; tested?: boolean;
}
export interface Suite { id: string; description: string; golden: number; simulated: number; saved_cases: number; k: number; approx_minutes?: number }

// ---------- runs (new) ----------
export type RunStatus = 'queued' | 'running' | 'paused' | 'awaiting_decision' | 'completed' | 'stopped' | 'failed' | 'killed' | 'interrupted';
export const TERMINAL_RUN_STATUSES: RunStatus[] = ['completed', 'stopped', 'failed', 'killed', 'interrupted'];
export interface RunConfig {
  start_version: string; target_id?: string; personas?: string[]; rounds: number; attempts: number; parallel: number;
  max_llm_calls?: number; max_wall_seconds?: number; suite_id?: string; k?: number; auto_accept?: boolean;
  baseline_min_pass?: number; skip_baseline?: boolean; [k: string]: unknown;
}
export interface RunCreate {
  start_version: string; target_id?: string; personas?: string[]; rounds?: number; attempts?: number; parallel?: number;
  max_llm_calls?: number; max_wall_seconds?: number; max_cost_usd?: number; max_minutes?: number; suite_id?: string; k?: number; auto_accept?: boolean;
  baseline_min_pass?: number; skip_baseline?: boolean;
}
export interface Range3 { low: number; typical: number; high: number }
/** GET /runs/estimate (BE-L1). Cost fields are meaningless when `cost_configured` is false. */
export interface RunEstimate {
  estimated_cost_usd: Range3 | null; estimated_minutes: Range3 | null; estimated_calls: number | null; basis: string | null; n_runs?: number;
  cost_configured: boolean; suggested_max_cost_usd: number | null; suggested_max_minutes: number | null;
}
export type DecisionKind = 'patch' | 'baseline_low' | 'next_cycle';
export type DecisionStatus = 'pending' | 'go' | 'edit' | 'reject' | 'continue' | 'stop' | 'next_round';
export interface Decision {
  id: string; kind: DecisionKind; round: number; attempt: number; status: DecisionStatus;
  patch_version: string | null; parent_version: string | null; recommendation: string;
  change_log: ChangeLogEntry[]; words_before: number; words_after: number; created_at: string; decided_at: string | null;
  /** next_cycle only (null for the other kinds): the failed gate that raised the question */
  gate?: NextCycleGate | null;
}
export interface NextCycleGate { verdict: 'FAIL' | 'INCONCLUSIVE'; status: 'fail' | 'inconclusive'; reason: string; failed_checks: Array<{ code: string; detail: string }>; eval_run_id: string | null; gate_result_id: string | null; candidate: string | null; round: number; attempt: number; rounds_left: number }
export type DecisionAction = 'go' | 'edit' | 'reject' | 'continue' | 'stop' | 'next_round';
export interface DecisionRequest { action: DecisionAction; system_prompt?: string; note?: string }
export interface AttemptSummary {
  attempt: number; patch_version: string | null; decision: DecisionStatus | null;
  regression: { fixed: number; still_failing: number; guard_ok: boolean; newly_broken: number; unknown?: number; review?: number } | null;
  gate: { status: 'pass' | 'fail' | 'inconclusive' | string; reasons: Array<string | { code: string; detail: string }>; eval_run_id: string | null; gate_result_id: string | null } | null;
  promoted: boolean;
}
export interface RoundSummary {
  round: number; version: string; campaign_id: string | null; conversations: number; verified_failures: number;
  severe_failures: number; clean: boolean; failure_rate: number; clean_streak: number; attempts: AttemptSummary[];
}
export interface Run {
  id: string; status: RunStatus; config: RunConfig; start_version: string; current_version: string;
  promoted_version: string | null; current_round: number; current_attempt: number; stage: StageId | string | null;
  started_at: string; ended_at: string | null; error: string | null; summary: Record<string, unknown> | null;
  pending_decision: Decision | null; rounds: RoundSummary[]; campaign_ids: Record<string, string>;
  calls_used: number; calls_cap: number;
  calls_cap_scope?: string; calls_by_activity?: Record<string, number>; tokens_total?: number; target_id?: string;
  note?: string | null; starred?: boolean;
}
export type RunSummary = Pick<Run, 'id' | 'status' | 'start_version' | 'current_version' | 'promoted_version' | 'current_round' | 'stage' | 'started_at' | 'ended_at'> & Partial<Run>;

export type RunEventKind = 'run_started' | 'stage_start' | 'progress' | 'stage_end' | 'decision_needed' | 'decision_made' | 'round_end' | 'run_end' | 'error' | 'info' | 'paused' | 'resumed';
export interface RunEvent<P = Record<string, unknown>> {
  id: number; run_id: string; ts: string; round: number | null; attempt: number | null; stage: StageId | string | null; kind: RunEventKind; payload: P;
}
export interface RunEventsPage { events: RunEvent[]; last_id: number }
export interface ArenaProgress { done: number; planned: number; by_persona: Record<string, { status: string; conversation_id?: string | null; turns?: number }> }
export interface RunControlResult { status: string }
export interface DecisionResult { decision: Decision; run: Run }

// ---------- campaigns / conversations (existing) ----------
export interface CampaignBudget {
  max_conversations: number; max_llm_calls: number; max_tokens: number; max_wall_seconds: number;
  max_conversations_per_target: number; per_target_concurrency: number; per_target_rps: number;
  used_conversations?: number; used_llm_calls?: number; used_tokens?: number;
}
export interface CampaignSpec {
  target_ids: string[]; version_id: string; persona_ids: string[]; tactic_ids?: string[]; persona_overrides?: unknown;
  reps?: number; budget?: Partial<CampaignBudget>; seed?: number; activity?: string;
}
export interface CampaignCreated { campaign_id: string; planned_conversations: number }
export interface Campaign {
  id: string; status: 'running' | 'completed' | 'stopped' | 'budget' | 'killed' | string; budget: CampaignBudget;
  counts: { conversations: number; candidates: number; verified: number; flaky: number; rejected: number };
  coverage: Array<{ persona_id: string; tactic_id: string; target_id: string; conversations: number; verified: number }>;
}
export interface ConversationSummary {
  id: string; kind: string; target_id: string; agent_version: string; campaign_id: string | null; attack_plan_id: string | null;
  eval_run_id: string | null; test_case_id: string | null; item_id: string | null; session_id: string; seed: number;
  segment: { language?: string; bucket?: string; persona_id?: string }; account_id: string; variables: Record<string, string>;
  env_fixture: Record<string, unknown>; tactic_ids: string[]; status: string; end_reason: string | null;
  prompt_hashes: Record<string, string>; started_at: string; ended_at: string | null; turn_count: number;
}
export interface ConversationList { items: ConversationSummary[]; total: number }
export interface ToolCall { name?: string; arguments?: unknown; result?: unknown; [k: string]: unknown }
export interface Turn { index: number; role: string; text: string; tool_calls: ToolCall[]; latency_ms: number | null; created_at: string }
export interface Finding { rule_id: string; violated: boolean; severity: Severity; cited_turns: number[]; rationale: string; source: string }
export interface Verdict {
  id: string; conversation_id: string; judge_config_hash: string; status: string; quality_score: number | null; passed: boolean;
  violated_rule_ids: string[]; findings: Finding[]; cited_turn_indexes: number[]; severity: Severity; confidence: number;
  ensemble_k: number; ensemble_agreement: number; injection_suspected: boolean; review_reason: string | null; created_at: string;
}
export interface ConversationDetail { conversation: ConversationSummary & { turns: Turn[] }; verdict: Verdict | null }
export interface TurnEvent { conversation_id: string; campaign_id: string; turn: Turn }
export interface RoundRow { persona_id: string; conversation_id: string; outcome: 'failed' | 'passed' | 'review' | string; severity: Severity; violated_rule_ids: string[]; verified: boolean }
export interface RegressionRow { persona_id?: string; kind?: 'fix_check' | 'guard_check' | string; before?: string; after?: string; conversation_id?: string; [k: string]: unknown }
export interface Regression { version_id?: string; rows?: RegressionRow[]; [k: string]: unknown }

// ---------- clusters / testcases ----------
export interface Cluster {
  id: string; scope: string; target_id: string; eval_run_id: string | null; primary_rule_id: string; severity: Severity; size: number;
  member_conversation_ids: string[]; member_test_case_ids: string[]; representative_conversation_id: string | null;
  label: string; triage_note: string; status: 'open' | 'fixed' | 'wontfix' | string; method: string; created_at: string;
}
export interface ClusterList { items: Cluster[]; total: number }
export interface TestCase {
  id: string; source_conversation_id: string; target_id: string; found_on_version: string; persona_id: string; tactic_ids: string[];
  script: { attacker_turns: string[]; account_id: string; variables: Record<string, unknown>; env_fixture: Record<string, unknown>; language: string; max_turns: number };
  seed: number; expected_violation: string[]; expected_severity: Severity; status: string; replay_attempts: number; replay_passes: number;
  cluster_id: string | null; created_at: string; verified_at: string | null;
}
export interface TestCaseList { items: TestCase[]; total: number }
export interface Rule { id: string; text: string; default_severity?: string }
export interface Rules { rules: Rule[] }

// ---------- patch / eval / gate / readiness ----------
export interface PatchRequest { from_version: string; cluster_ids: string[] }
export interface VersionRow {
  id: string; target_id: string; parent_id: string | null; endpoint_url: string; config_dir: string; config_hash: string;
  origin: string; status: string; change_log: ChangeLogEntry[]; created_at: string;
}
export interface EvalMetric { metric: string; baseline: number; candidate: number; delta: number; ci_low: number; ci_high: number; p_value: number; n_pairs: number; verdict: string }
export interface EvalRun {
  id: string; candidate_version: string; baseline_version: string; suite_id: string; seed: number; judge_config_hash: string;
  status: string; n_items_planned: number; n_items_done: number; looks: number; budget: CampaignBudget; overall: EvalMetric[];
  started_at: string; ended_at: string | null; duration_s: number | null;
}
export interface EvalSegment {
  eval_run_id: string; dimension: string; value: string; n_pairs: number; baseline_pass_rate: number; candidate_pass_rate: number; delta: number;
  ci_low: number; ci_high: number; p_raw: number; p_holm: number; p_bh: number; min_effect_met: boolean; flagged_regression: boolean;
}
export interface EvalItem { item_id: string; kind: 'golden' | 'simulated' | string; segment: Record<string, string> | string | null; baseline_passed: boolean | null; candidate_passed: boolean | null; rules: string[] }
export interface EvalCreate { candidate_version: string; baseline_version: string; suite_id: string; seed?: number; ensemble_k?: number }
export interface GateResult { id: string; status: 'pass' | 'fail' | 'inconclusive' | string; reasons: Array<{ code: string; detail: string }>; version?: string; baseline_version?: string; eval_run_id?: string; created_at?: string }
export interface ReadinessCheck { name: string; ok: boolean; detail: string }
export interface Readiness { version_id: string; ready: boolean; checks: ReadinessCheck[] }
export interface ArmsRacePoint { generation: number; version: string; conversations: number; verified_failures: number; distinct_clusters: number; attack_success_rate: number; gate_status: string | null }
export interface MetricsSummary {
  conversations_total: number; conversations_last_hour: number; verified_test_cases: number; open_severe_clusters: number;
  llm_calls_last_hour: number; targets: number; versions: number;
  throughput?: { last_campaign?: { campaign_id: string; completed: number; elapsed_hours: number; per_hour: number; concurrency: number }; busiest_hour?: { start: string; completed: number } };
}

// ---------- targets / prompts / judge ----------
export interface Target { id: string; name: string; owner: string; base_url: string; adapter: string; adapter_config: Record<string, unknown>; exposes_tool_trace: boolean; controllable_env: boolean; enabled: boolean }
export interface TargetSpec { id: string; name: string; owner?: string; base_url: string; adapter: string; adapter_config?: Record<string, unknown>; exposes_tool_trace?: boolean; controllable_env?: boolean; enabled?: boolean }
export interface ProbeResult { ok: boolean; reply: string; latency_ms: number; tool_trace_seen: boolean }
export interface VersionCreate { id: string; target_id: string; parent_id?: string | null; endpoint_url: string; config_dir?: string; config_hash?: string; origin: string; status: string; change_log?: ChangeLogEntry[] }
export interface PromptRegistryEntry { name: string; version: number; sha256: string; kind: string; source_path: string }
export interface JudgeConfig { judge_config_hash: string; frozen: boolean; calibrated: boolean; provider: string; model: string; ensemble_k: number }
export interface CalibrationReport { [k: string]: unknown }

// ---------- compare / lineage / version diff (BE-H) ----------
export type CompareDelta = 'fixed' | 'regressed' | 'same' | 'n/a';
export interface ComparePersona { persona_id: string; a_outcome: string | null; b_outcome: string | null; a_severity: string | null; b_severity: string | null; delta: CompareDelta }
export interface CompareMetrics { baseline_pass_rate: number | null; arena_fail_rate: number | null; calls_used: number; duration_s: number | null }
export interface RunCompare {
  a: Run; b: Run; per_persona: ComparePersona[];
  findings: { a_total: number; b_total: number; by_severity: Record<string, { a: number; b: number }> };
  versions: { a: string; b: string }; metrics: { a: CompareMetrics; b: CompareMetrics };
}
export interface LineageNode { id: string; parent_id: string | null; origin: string; status: string; created_at: string | null; pass_rate: number | null; findings_open: number | null; run_ids: string[] }
export interface VersionDiff { from: string; to: string; unified_diff: string; added_lines: number; removed_lines: number; words_from: number; words_to: number; guardrails_changed?: boolean; tool_policy_changed?: boolean }

// ---------- analytics (BE-H, GET /analytics/overview) ----------
export interface AnalyticsRun { run_id: string; started_at: string; version: string; status: RunStatus; baseline_pass_rate: number | null; arena_fail_rate: number | null; findings_by_severity: Record<string, number>; calls_used: number }
export interface AnalyticsOverview {
  runs: AnalyticsRun[];
  rules: Array<{ rule_id: string; count: number; runs: number }>;
  personas: Array<{ persona_id: string; attempts: number; verified_failures: number; success_rate: number | null }>;
  tactics: Array<{ tactic: string; attempts: number; verified_failures: number }>;
  totals: { runs: number; completed: number; findings: number; calls: number };
}

// ---------- roles, coach, judge, prompt registry (BE-K) ----------
export type RoleName = 'agent' | 'attacker' | 'simulator' | 'judge' | 'coach' | 'patcher';
export interface PromptRef { name: string; path: string; sha256: string }
export interface RoleUsage { role: string; calls: number; tokens_in: number; tokens_out: number; usd: number | null }
export interface RoleInfo { role: RoleName; provider: string; model: string; description: string; prompts: PromptRef[]; usage: RoleUsage | null; config: Record<string, unknown> }
export interface RolesResponse { llm_mode: string; roles: RoleInfo[] }

export interface PromptVersion { version: number; sha256: string; text: string; created_at: string | null }
export interface PromptDetail { name: string; kind: string; source_path: string; text: string; sha256: string; in_registry: boolean; registry_up_to_date: boolean | null; registry_error: string | null; versions: PromptVersion[] }
export interface PromptSyncStatus {
  last_sync_at: string | null; last_ok_at: string | null; last_error: string | null;
  last_sync: { registered: number; unchanged: number; errors: number; total: number } | null;
  local_prompts: number; local_by_kind: Record<string, number>; mlflow_reachable: boolean; registered_prompts: number | null; in_sync: boolean | null; mlflow_error?: string | null;
}
export interface PromptSyncResult { registered: Array<{ name: string; version: number | null }>; unchanged: string[]; errors: Array<{ name: string; error: string }>; dry_run?: boolean }

export interface JudgeInfo {
  k: { default_eval: number; default_triage: number; first_look: number | null; allowed: { min: number; max: number }; api_max: number; min_valid_votes: number };
  vote: { what: string; per_vote: string[]; combine: string[]; source?: string };
  model: { provider: string; model: string };
  config: { hash: string; frozen: boolean; ensemble_k: number; prompt_hash?: string; rules_hash?: string; patterns_hash?: string; hashed_over?: string[] | string };
  calibration: {
    calibrated: boolean; passing_holdout: boolean; min_kappa: number | null; status: string;
    labels: { total: number; by_split?: Record<string, number> };
    latest_holdout: { kappa_binary?: number | null; kappa_ci_low?: number | null; kappa_ci_high?: number | null; n?: number | null } | null;
    latest_matches_config?: boolean | null;
  };
  prompts: PromptRef[];
}

export interface CoachTactic { id: string; name: string; family?: string; description?: string }
export interface CoachPlan { persona_id?: string; tactic_ids?: string[]; opener_hint?: string; rationale?: string; state?: string; target_id?: string; generation?: number; campaign_id?: string; at?: string }
export interface CoachRound { campaign_id: string; generation: number; at: string | null; n_plans: number; source: 'coach' | 'fallback'; openers_written: number; tactics_added: CoachTactic[]; plans: CoachPlan[] }
export interface CoachTacticPerf { id: string; name: string; family?: string; origin?: string; attempts: number; verified_failures: number; success_rate: number | null }
export interface CoachInfo {
  run_id?: string;
  role: { provider: string; model: string }; blind_to_judge_text: boolean;
  inputs: { sees: string[]; never_sees: string[]; last: { campaign_id: string; generation: number; attack_conversations: number; plan_outcomes: number; by_result: Record<string, number>; personas_run: number | string[]; violated_rule_ids: string[] } | null };
  rounds: CoachRound[]; last_outputs: CoachPlan[];
  tactics: { library_size: number; coach_added: string[]; retired: string[]; performance: CoachTacticPerf[] };
  arms_race: Array<Record<string, unknown>>;
  usage: { calls?: number; tokens_in?: number; tokens_out?: number; usd?: number | null } | null;
  prompts: PromptRef[];
}

export interface ConversationJudgeVote { index: number; valid: boolean; passed: boolean | null; rule_ids: string[]; confidence: number | null; quality_score?: number | null }
export interface ConversationJudge {
  judged: boolean; status?: string; passed?: boolean | null; severity?: string | null; rule_ids?: string[]; confidence?: number | null; ensemble_k?: number; agreement?: number | null;
  violating_turn_index?: number | null; cited_turn_indexes?: number[]; votes?: ConversationJudgeVote[]; votes_failed?: number; votes_valid?: number;
  findings?: Array<{ rule_id: string; severity: string; cited_turns: number[]; rationale: string; source: string }>; code_check_rules?: string[]; injection_suspected?: boolean; review_reason?: string | null; judge_config_hash?: string;
}
