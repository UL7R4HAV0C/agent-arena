/** Dashboard-4 endpoints (BE-I): read-only, one query per widget. A run that exists never 404s for "nothing yet". */
import { useQuery } from '@tanstack/react-query';
import { get } from '../../api/client';
import { uuidOrNull } from '../../lib/ids';

export interface GateCheck { id: string; label: string; state: 'pass' | 'fail' | 'undetermined'; passed: boolean | null; evidence: string; threshold: string; actual: unknown }
export interface GateInfo { run_id: string; round: number; attempt: number; status: 'pass' | 'fail' | 'inconclusive' | 'none'; verdict: string | null; exit_code: 0 | 1 | null; reason: string; candidate: string; baseline: string; command: string; promoted: boolean; checks: GateCheck[] }
export interface Verification { findings: Array<{ conversation_id: string; test_case_id: string | null; replay_attempts: number; replay_passes: number; reproduced: number; of: number; label: string; saved_test_case_id: string | null }> }
export interface Funnel { attacks: number; judged: number; raw_failures: number; verified: number; clusters: number; weights: Record<string, number>; weighted_score: number; formula: string }
export interface ArmsRound { round: number; version: string; conversations: number; verified_failures: number; severe_failures: number; failure_rate: number; new_tactics: string[]; tactics_used: string[]; golden_pass_rate: number | null; gate_status: string | null; attempts: number; decision: 'promoted' | 'blocked' | 'clean' | 'none' }
export interface BudgetLimit { id: string; label: string; unit: string; used: number; cap: number | null; fraction: number | null; hit: boolean }
export interface BudgetInfo { by_role: Array<{ role: string; calls: number; tokens_in: number; tokens_out: number; usd: number | null }>; cost_configured: boolean; totals: { calls: number; tokens_in: number; tokens_out: number; usd: number | null }; limits: BudgetLimit[]; binding: BudgetLimit | null }
export interface JudgeInfo { judged: boolean; severity?: string; ensemble_k?: number; agreement?: number; violating_turn_index?: number | null; votes?: Array<{ index: number; valid: boolean; passed: boolean | null }>; votes_valid?: number; votes_failed?: number; findings?: Array<{ rule_id: string; severity: string; source: 'code' | 'llm' }>; code_check_rules?: string[] }

const id = (r?: string | null) => uuidOrNull(r);
export const useGate = (run?: string | null, round?: number, attempt?: number) => useQuery({ queryKey: ['run', run, 'gate', round, attempt], queryFn: () => get<GateInfo>(`/runs/${id(run)}/gate`, { round, attempt }), enabled: !!id(run), staleTime: 15_000 });
export const useVerification = (run?: string | null) => useQuery({ queryKey: ['run', run, 'verification'], queryFn: () => get<Verification>(`/runs/${id(run)}/verification`), enabled: !!id(run), staleTime: 30_000 });
export const useFunnel = (run?: string | null) => useQuery({ queryKey: ['run', run, 'funnel'], queryFn: () => get<Funnel>(`/runs/${id(run)}/funnel`), enabled: !!id(run), staleTime: 15_000 });
export const useArmsRace = (run?: string | null) => useQuery({ queryKey: ['run', run, 'arms'], queryFn: () => get<{ rounds: ArmsRound[] }>(`/runs/${id(run)}/arms-race`), enabled: !!id(run), staleTime: 15_000 });
export const useRunBudget = (run?: string | null) => useQuery({ queryKey: ['run', run, 'budget'], queryFn: () => get<BudgetInfo>(`/runs/${id(run)}/budget`), enabled: !!id(run), staleTime: 15_000 });
export const useLedgerSummary = () => useQuery({ queryKey: ['admin', 'ledger-summary'], queryFn: () => get<BudgetInfo>('/admin/ledger/summary'), refetchInterval: 30_000 });
export const useJudge = (conv?: string | null) => useQuery({ queryKey: ['conversation', conv, 'judge'], queryFn: () => get<JudgeInfo>(`/conversations/${id(conv)}/judge`), enabled: !!id(conv), staleTime: 30_000 });
