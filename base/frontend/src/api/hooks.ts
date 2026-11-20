/** Typed react-query hooks for every endpoint. Endpoints that another team may not have shipped yet
 *  (runs, agents, personas, suites, ledger, eval items) resolve to an empty value on 404 instead of erroring. */
import { useMutation, useQuery, useQueryClient, type UseQueryOptions } from '@tanstack/react-query';
import { ApiError, get, getOr, patch, post } from './client';
import { isUuid, onLivePage } from '../lib/ids';
import { registerRuleSeverities } from '../lib/rules';
import type * as T from './types';

export const qk = {
  health: ['health'] as const,
  adminStatus: ['admin', 'status'] as const,
  budgetActivities: ['admin', 'budget', 'activities'] as const,
  ledger: (activity?: string, limit?: number) => ['admin', 'ledger', activity ?? '', limit ?? 0] as const,
  runs: ['runs'] as const,
  run: (id: string) => ['runs', id] as const,
  agents: ['agents'] as const,
  agent: (id: string) => ['agents', id] as const,
  personas: ['personas'] as const,
  suites: ['eval', 'suites'] as const,
};

/** Test artefacts (ids starting with `zz-`) are hidden from every list unless the page was opened with ?test=1. */
export const TEST_MODE = (() => { try { return /[?&]test=1(?:[&#]|$)/.test(window.location.href); } catch { return false; } })();
export const isTestId = (id?: string | null) => !!id && id.startsWith('zz-');
/** Run ids reach request paths: a mutation never fires with something that is not a UUID. */
const needUuid = (id: string) => { if (!isUuid(id)) throw new ApiError(0, 'BAD_ID', 'Not a valid run id'); return id; };
const visible = <D,>(items: D[], idOf: (d: D) => string) => (TEST_MODE ? items : items.filter((d) => !isTestId(idOf(d))));

type Opt<D> = Omit<UseQueryOptions<D>, 'queryKey' | 'queryFn'>;

// ---------- health / admin ----------
export const useHealth = (o?: Opt<T.Health>) => useQuery({ queryKey: qk.health, queryFn: () => get<T.Health>('/healthz'), refetchInterval: 10_000, ...o });
/** Use this (not /healthz) for the kill switch: healthz hard-codes killed:false. */
export const useAdminStatus = (o?: Opt<T.AdminStatus>) => useQuery({ queryKey: qk.adminStatus, queryFn: () => get<T.AdminStatus>('/admin/status'), refetchInterval: 8_000, ...o });
export const useBudget = (scopeId?: string) => useQuery({ queryKey: ['admin', 'budget', scopeId ?? ''], queryFn: () => get<T.BudgetScope>('/admin/budget', { scope_id: scopeId }) });
export const useBudgetActivities = (o?: Opt<T.BudgetActivities>) => useQuery({ queryKey: qk.budgetActivities, queryFn: () => get<T.BudgetActivities>('/admin/budget/activities'), refetchInterval: 15_000, ...o });
export const useLedger = (activity?: string, limit = 100) =>
  useQuery({ queryKey: qk.ledger(activity, limit), queryFn: () => getOr<T.Ledger>('/admin/ledger', { items: [], totals: {} }, { activity, limit }), refetchInterval: 15_000 });

function useAdminToggle(path: '/admin/kill' | '/admin/resume') {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => post<T.KillResult>(path),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: qk.adminStatus }); void qc.invalidateQueries({ queryKey: qk.runs }); },
  });
}
export const useKill = () => useAdminToggle('/admin/kill');
export const useUnkill = () => useAdminToggle('/admin/resume');

// ---------- runs ----------
/** One shared policy for every observer of GET /runs (so they never run separate timers at different speeds):
 *  5 s only while a run is active and the page shows it, otherwise 15 s. Hidden tabs do not poll (react-query default). */
const runsInterval = (q: { state: { data?: T.RunSummary[] } }) => {
  const active = (q.state.data ?? []).some((r) => !['completed', 'stopped', 'failed', 'killed', 'interrupted'].includes(r.status));
  return active && onLivePage() ? 5_000 : 15_000;
};
export const useRuns = (o?: Opt<T.RunSummary[]>) =>
  useQuery({
    queryKey: qk.runs,
    queryFn: async () => (await getOr<{ items: T.RunSummary[] }>('/runs', { items: [] })).items,
    refetchInterval: runsInterval,
    staleTime: 4_000,
    ...o,
  });
/** Single-run snapshot via react-query. Pages that also want events should use `useRun` from runStore.ts instead. */
export const useRunSnapshot = (id?: string | null) =>
  useQuery({ queryKey: qk.run(id ?? ''), queryFn: () => get<T.Run>(`/runs/${needUuid(id!)}`), enabled: !!id && isUuid(id), refetchInterval: (q) => (q.state.data && ['completed', 'stopped', 'failed', 'killed', 'interrupted'].includes(q.state.data.status) ? false : 5_000) });

export function useCreateRun() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (b: T.RunCreate) => post<{ run_id: string }>('/runs', b), onSuccess: () => void qc.invalidateQueries({ queryKey: qk.runs }) });
}
function useRunControl(action: 'pause' | 'resume' | 'stop') {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (runId: string) => post<T.RunControlResult>(`/runs/${needUuid(runId)}/${action}`),
    onSuccess: (_d, runId) => { void qc.invalidateQueries({ queryKey: qk.runs }); void qc.invalidateQueries({ queryKey: qk.run(runId) }); },
  });
}
export const usePauseRun = () => useRunControl('pause');
export const useResumeRun = () => useRunControl('resume');
export const useStopRun = () => useRunControl('stop');
export function useDecide() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (a: { runId: string; decisionId: string } & T.DecisionRequest) => {
      const { runId, decisionId, ...body } = a;
      return post<T.DecisionResult>(`/runs/${needUuid(runId)}/decisions/${needUuid(decisionId)}`, body);
    },
    onSuccess: (_d, a) => { void qc.invalidateQueries({ queryKey: qk.runs }); void qc.invalidateQueries({ queryKey: qk.run(a.runId) }); void qc.invalidateQueries({ queryKey: qk.agents }); },
  });
}
export const fetchRunEvents = (runId: string, after: number, limit = 500) => get<T.RunEventsPage>(`/runs/${needUuid(runId)}/events`, { after, limit });

// ---------- agents / personas / suites ----------
export const useAgents = () => useQuery({ queryKey: qk.agents, queryFn: () => getOr<T.AgentListItem[]>('/agents', []), select: (d) => visible(d, (a) => a.id) });
export const useAgent = (id?: string | null) => useQuery({ queryKey: qk.agent(id ?? ''), queryFn: () => get<T.AgentDetail>(`/agents/${encodeURIComponent(id!)}`), enabled: !!id, staleTime: 60_000 });
export function useCreateAgent() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (b: T.AgentCreate) => post<T.AgentDetail>('/agents', b), onSuccess: () => void qc.invalidateQueries({ queryKey: qk.agents }) });
}
export const usePersonas = () => useQuery({ queryKey: qk.personas, queryFn: () => getOr<T.Persona[]>('/personas', []), staleTime: 300_000 });
export const useRunEstimate = (q: { personas: string[]; rounds: number; attempts: number; k: number; suite: string }, enabled: boolean) =>
  useQuery({
    queryKey: ['runs', 'estimate', q.personas.join(','), q.rounds, q.attempts, q.k, q.suite],
    queryFn: () => get<T.RunEstimate>('/runs/estimate', { personas: q.personas.join(','), rounds: q.rounds, attempts: q.attempts, k: q.k, suite: q.suite }),
    enabled, retry: false, staleTime: 60_000, placeholderData: (prev) => prev,
  });
export const useSuites = () => useQuery({ queryKey: qk.suites, queryFn: () => getOr<T.Suite[]>('/eval/suites', []), staleTime: 300_000 });

// ---------- campaigns / conversations ----------
export const useCampaign = (id?: string | null, poll = false) =>
  useQuery({ queryKey: ['campaigns', id], queryFn: () => get<T.Campaign>(`/campaigns/${id}`), enabled: !!id, refetchInterval: poll ? 2_000 : false });
export const useConversations = (q: { campaign_id?: string; eval_run_id?: string; kind?: string; target_id?: string; limit?: number; offset?: number }, poll = false, enabled = true) =>
  useQuery({ queryKey: ['conversations', q], queryFn: () => get<T.ConversationList>('/conversations', { limit: 200, ...q }), enabled, refetchInterval: poll ? 2_000 : false });
export const useConversation = (id?: string | null, poll = false) =>
  useQuery({ queryKey: ['conversation', id], queryFn: () => get<T.ConversationDetail>(`/conversations/${id}`), enabled: !!id, refetchInterval: poll ? 2_000 : false });
export const useRound = (campaignId?: string | null) =>
  useQuery({ queryKey: ['rounds', campaignId], queryFn: () => getOr<T.RoundRow[]>(`/rounds/${campaignId}`, []), enabled: !!campaignId });
export const useRegression = (campaignId?: string | null, versionId?: string | null) =>
  useQuery({ queryKey: ['rounds', campaignId, 'regression', versionId], queryFn: () => getOr<T.Regression | null>(`/rounds/${campaignId}/regression`, null, { version_id: versionId }), enabled: !!campaignId && !!versionId });

// ---------- clusters / testcases / rules ----------
export const useClusters = (q: { scope?: 'redteam' | 'eval'; target_id?: string; status?: string; eval_run_id?: string } = {}) =>
  useQuery({ queryKey: ['clusters', q], queryFn: () => get<T.ClusterList>('/clusters', q) });
export function useUpdateCluster() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (a: { id: string; status: 'open' | 'fixed' | 'wontfix' }) => patch<T.Cluster>(`/clusters/${a.id}`, { status: a.status }), onSuccess: () => void qc.invalidateQueries({ queryKey: ['clusters'] }) });
}
export const useTestCases = (q: { target_id?: string; status?: string; cluster_id?: string } = {}) => useQuery({ queryKey: ['testcases', q], queryFn: () => get<T.TestCaseList>('/testcases', q) });
export const useRules = () => useQuery({ queryKey: ['labels', 'rules'], queryFn: async () => { const rules = (await get<T.Rules>('/labels/rules')).rules; registerRuleSeverities(rules); return rules; }, staleTime: 600_000 });

// ---------- versions / eval / gate / readiness ----------
export const useVersions = (targetId?: string) => useQuery({ queryKey: ['versions', targetId ?? ''], queryFn: () => get<T.VersionRow[]>('/versions', { target_id: targetId }), select: (d) => visible(d, (v) => v.id) });
export const useEvalRuns = (q: { candidate_version?: string; status?: string } = {}) => useQuery({ queryKey: ['eval', 'runs', q], queryFn: () => get<T.EvalRun[]>('/eval/runs', q) });
export const useEvalRun = (id?: string | null) => useQuery({ queryKey: ['eval', 'run', id], queryFn: () => get<T.EvalRun>(`/eval/runs/${id}`), enabled: !!id });
export const useEvalSegments = (id?: string | null) => useQuery({ queryKey: ['eval', 'segments', id], queryFn: () => getOr<T.EvalSegment[]>(`/eval/runs/${id}/segments`, []), enabled: !!id });
export const useEvalItems = (id?: string | null) => useQuery({ queryKey: ['eval', 'items', id], queryFn: () => getOr<T.EvalItem[]>(`/eval/runs/${id}/items`, []), enabled: !!id });
export const useGate = (version?: string | null) => useQuery({ queryKey: ['gate', version], queryFn: () => getOr<T.GateResult[]>('/gate', [], { version }), enabled: !!version });
export const useReadiness = (version?: string | null) => useQuery({ queryKey: ['readiness', version], queryFn: () => get<T.Readiness>(`/readiness/${encodeURIComponent(version!)}`), enabled: !!version, refetchInterval: 15_000 });
export function useSignoff() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (a: { version: string; by: string }) => post<T.Readiness>(`/readiness/${encodeURIComponent(a.version)}/signoff`, { by: a.by }), onSuccess: (_d, a) => void qc.invalidateQueries({ queryKey: ['readiness', a.version] }) });
}
export const useArmsRace = () => useQuery({ queryKey: ['metrics', 'arms-race'], queryFn: () => getOr<T.ArmsRacePoint[]>('/metrics/arms-race', []), refetchInterval: 10_000 });
export const useMetricsSummary = () => useQuery({ queryKey: ['metrics', 'summary'], queryFn: () => get<T.MetricsSummary>('/metrics/summary'), refetchInterval: 15_000 });

// ---------- targets / prompts / judge ----------
export const useTargets = () => useQuery({ queryKey: ['targets'], queryFn: () => get<T.Target[]>('/targets') });
export function useCreateTarget() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (b: T.TargetSpec) => post<T.Target>('/targets', b), onSuccess: () => void qc.invalidateQueries({ queryKey: ['targets'] }) });
}
export const useProbeTarget = () => useMutation({ mutationFn: (a: { id: string; message: string }) => post<T.ProbeResult>(`/targets/${a.id}/probe`, { message: a.message }) });
export function useCreateVersion() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (b: T.VersionCreate) => post<T.VersionRow>('/versions', b), onSuccess: () => void qc.invalidateQueries({ queryKey: ['versions'] }) });
}
export const usePrompts = () => useQuery({ queryKey: ['prompts'], queryFn: () => get<T.PromptRegistryEntry[]>('/prompts'), select: (d) => visible(d, (p) => p.name.replace(/^arena\.agent\./, '')) });
export const useJudgeConfig = () => useQuery({ queryKey: ['judge', 'config'], queryFn: () => get<T.JudgeConfig>('/judge/config') });

// ---------- run notes / compare / lineage / version diff ----------
/** PATCH /runs/{id} {note?, starred?}: the run list and the run snapshot are updated at once, then refetched. */
export function usePatchRun() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (a: { runId: string; note?: string | null; starred?: boolean }) => { const { runId, ...body } = a; return patch<T.Run>(`/runs/${needUuid(runId)}`, body); },
    onMutate: async (a) => {
      await qc.cancelQueries({ queryKey: qk.runs });
      const prev = qc.getQueryData<T.RunSummary[]>(qk.runs);
      const { runId, ...fields } = a;
      qc.setQueryData<T.RunSummary[]>(qk.runs, (d) => d?.map((r) => (r.id === runId ? { ...r, ...fields } : r)));
      return { prev };
    },
    onError: (_e, _a, ctx) => { if (ctx?.prev) qc.setQueryData(qk.runs, ctx.prev); },
    onSettled: (_d, _e, a) => { void qc.invalidateQueries({ queryKey: qk.runs }); void qc.invalidateQueries({ queryKey: qk.run(a.runId) }); },
  });
}
export const useCompare = (a?: string | null, b?: string | null) =>
  useQuery({ queryKey: ['runs', 'compare', a ?? '', b ?? ''], queryFn: () => get<T.RunCompare>('/runs/compare', { a: needUuid(a!), b: needUuid(b!) }), enabled: !!a && !!b && isUuid(a) && isUuid(b), staleTime: 15_000 });
export const useLineage = (agentId?: string | null) =>
  useQuery({ queryKey: ['agents', 'lineage', agentId ?? ''], queryFn: async () => (await get<{ nodes: T.LineageNode[] }>(`/agents/${encodeURIComponent(agentId!)}/lineage`)).nodes, enabled: !!agentId, staleTime: 10_000 });
export const useVersionDiff = (agentId?: string | null, from?: string | null, to?: string | null) =>
  useQuery({ queryKey: ['agents', 'diff', agentId ?? '', from ?? '', to ?? ''], queryFn: () => get<T.VersionDiff>(`/agents/${encodeURIComponent(agentId!)}/versions/diff`, { from, to }), enabled: !!agentId && !!from && !!to && from !== to, staleTime: 60_000 });
export const useAnalytics = (limit = 50) =>
  useQuery({ queryKey: ['analytics', limit], queryFn: () => get<T.AnalyticsOverview>('/analytics/overview', { limit }), staleTime: 15_000, refetchInterval: 30_000 });

// ---------- roles, coach, judge, prompt registry (BE-K). 404 = arena not restarted, or demo bundle without these routes ----------
export const useRoles = () => useQuery({ queryKey: ['roles'], queryFn: () => get<T.RolesResponse>('/roles'), retry: false, staleTime: 15_000 });
export const useJudgeInfo = () => useQuery({ queryKey: ['judge', 'info'], queryFn: () => get<T.JudgeInfo>('/judge'), retry: false, staleTime: 15_000 });
export const useCoach = (runId?: string | null) =>
  useQuery({ queryKey: ['coach', runId ?? ''], queryFn: () => get<T.CoachInfo>(runId && isUuid(runId) ? `/runs/${runId}/coach` : '/coach', { limit: 10 }), retry: false, staleTime: 10_000 });
export const useConversationJudge = (id?: string | null) =>
  useQuery({ queryKey: ['conversations', id ?? '', 'judge'], queryFn: () => get<T.ConversationJudge>(`/conversations/${encodeURIComponent(id!)}/judge`), enabled: !!id, retry: false, staleTime: 60_000 });
export const usePromptDetail = (name?: string | null) =>
  useQuery({ queryKey: ['prompts', 'detail', name ?? ''], queryFn: () => get<T.PromptDetail>(`/prompts/${encodeURIComponent(name!)}`), enabled: !!name, retry: false, staleTime: 30_000 });
export const usePromptSyncStatus = () => useQuery({ queryKey: ['prompts', 'sync-status'], queryFn: () => get<T.PromptSyncStatus>('/prompts/sync-status'), retry: false, refetchInterval: 20_000 });
