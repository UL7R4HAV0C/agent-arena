/** Loads everything one report needs for ONE run (GET only). Query keys match the existing hooks, so the react-query cache is shared with the other pages. */
import { useMemo } from 'react';
import { useQueries } from '@tanstack/react-query';
import { get, getOr } from '../../api/client';
import { useAgents, useBudgetActivities, useJudgeConfig, usePersonas, useReadiness, useRules, useSuites } from '../../api/hooks';
import { useRun } from '../../api/runStore';
import type { AgentDetail, ConversationDetail, EvalRun, Regression, RoundRow, RunEvent } from '../../api/types';
import { roundFrozen } from '../arena/source';
import { regressionFromEvents } from '../result/helpers';

export interface RegressionData { summary: Record<string, number>; rows: Array<{ persona_id?: string; kind?: string; before?: string; after?: string; severity_after?: string; violated_after?: string[] }> }
export interface AttemptData { round: number; attempt: number; version: string; regression: RegressionData | null; evalRun: EvalRun | null }

const SEV = ['none', 'low', 'medium', 'high', 'critical'];
export const sevRank = (s?: string) => Math.max(0, SEV.indexOf(s ?? 'none'));

/** Failure patterns per rule over every verified/non-verified failing conversation of the run. */
export function patternSeeds(rows: Array<{ round: number; row: RoundRow }>) {
  const by = new Map<string, Array<{ round: number; row: RoundRow }>>();
  for (const x of rows) if (x.row.outcome === 'failed') for (const r of x.row.violated_rule_ids) by.set(r, [...(by.get(r) ?? []), x]);
  return [...by.entries()]
    .map(([rule, list]) => ({ rule, list, rep: [...list].sort((a, b) => Number(b.row.verified) - Number(a.row.verified) || sevRank(b.row.severity) - sevRank(a.row.severity))[0] }))
    .sort((a, b) => b.list.length - a.list.length || sevRank(b.rep.row.severity) - sevRank(a.rep.row.severity) || a.rule.localeCompare(b.rule))
    .slice(0, 5);
}

/** The version the regression really replayed (an edited patch is tested as `<patch>-edit`), from the regress stage_start event. */
const testedVersion = (events: RunEvent[], round: number, a: { attempt: number; patch_version: string | null }) => regressionFromEvents(events, round, a.attempt).candidate ?? a.patch_version;

export function useReportData(runId: string | null) {
  const r = useRun(runId, { sse: false });
  const run = r.run;
  const live = r.isLive;
  const rounds = useMemo(() => run?.rounds ?? [], [run?.rounds]);
  const verifyDone = r.stageStates.verify.state === 'done';
  const frozen = (round: number) => !!run && roundFrozen(run, round, verifyDone);

  const roundQ = useQueries({ queries: rounds.map((x) => ({ queryKey: ['rounds', x.campaign_id], queryFn: () => getOr<RoundRow[]>(`/rounds/${x.campaign_id}`, []), enabled: !!x.campaign_id && x.conversations > 0 && frozen(x.round), refetchInterval: live ? 6000 : false })) }); // a round with no conversations has no table (the API answers 404)
  const roundRows = useMemo(() => rounds.flatMap((x, i) => (roundQ[i]?.data ?? []).map((row) => ({ round: x.round, row }))), [rounds, roundQ]);

  const attemptsRef = useMemo(() => rounds.flatMap((x) => x.attempts.filter((a) => a.patch_version).map((a) => ({ round: x, a }))), [rounds]);
  const regQ = useQueries({ queries: attemptsRef.map(({ round, a }) => ({ queryKey: ['rounds', round.campaign_id, 'regression', testedVersion(r.events, round.round, a)], queryFn: () => getOr<Regression | null>(`/rounds/${round.campaign_id}/regression`, null, { version_id: testedVersion(r.events, round.round, a) }), enabled: !!round.campaign_id && frozen(round.round) && !!a.patch_version && !!a.regression && !regressionFromEvents(r.events, round.round, a.attempt).rows, refetchInterval: live ? 6000 : false })) });
  const evalQ = useQueries({ queries: attemptsRef.map(({ a }) => ({ queryKey: ['eval', 'run', a.gate?.eval_run_id ?? null], queryFn: () => get<EvalRun>(`/eval/runs/${a.gate?.eval_run_id}`), enabled: !!a.gate?.eval_run_id })) });

  const attempts: AttemptData[] = useMemo(() => attemptsRef.map(({ round, a }, i) => {
    const raw = regQ[i]?.data as { summary?: Record<string, number>; table?: RegressionData['rows']; rows?: RegressionData['rows'] } | null | undefined;
    let regression: RegressionData | null = null;
    const fromEv = regressionFromEvents(r.events, round.round, a.attempt).rows;
    const rows = raw?.table ?? raw?.rows ?? fromEv ?? null;
    if (rows || a.regression) regression = { summary: raw?.summary ?? (a.regression as unknown as Record<string, number>) ?? {}, rows: rows ?? [] };
    return { round: round.round, attempt: a.attempt, version: a.patch_version as string, regression, evalRun: evalQ[i]?.data ?? null };
  }), [attemptsRef, regQ, evalQ, r.events]);

  // agent details: start version, every patch, then the parents the patches point at (for the prompt diff)
  const firstIds = useMemo(() => [...new Set([run?.start_version, ...attemptsRef.map((x) => x.a.patch_version)].filter(Boolean) as string[])], [run?.start_version, attemptsRef]);
  const agentQ1 = useQueries({ queries: firstIds.map((id) => ({ queryKey: ['agents', id], queryFn: () => get<AgentDetail>(`/agents/${encodeURIComponent(id)}`), staleTime: 60_000 })) });
  const parentIds = useMemo(() => {
    const have = new Set(firstIds);
    return [...new Set(agentQ1.map((q) => q.data?.parent_id).filter((x): x is string => !!x && !have.has(x)))];
  }, [agentQ1, firstIds]);
  const agentQ2 = useQueries({ queries: parentIds.map((id) => ({ queryKey: ['agents', id], queryFn: () => get<AgentDetail>(`/agents/${encodeURIComponent(id)}`), staleTime: 60_000 })) });
  const agents = useMemo(() => {
    const m = new Map<string, AgentDetail>();
    for (const q of [...agentQ1, ...agentQ2]) if (q.data) m.set(q.data.id, q.data);
    return m;
  }, [agentQ1, agentQ2]);
  const agentList = useAgents();

  const last = rounds[rounds.length - 1];
  const lastPatch = [...attemptsRef].reverse()[0]?.a.patch_version ?? null;
  const releaseVersion = run ? run.promoted_version ?? lastPatch ?? last?.version ?? run.current_version : null;
  const readiness = useReadiness(releaseVersion);

  const seeds = useMemo(() => patternSeeds(roundRows), [roundRows]);
  const convIds = useMemo(() => [...new Set(seeds.map((s) => s.rep.row.conversation_id))], [seeds]);
  const convQ = useQueries({ queries: convIds.map((id) => ({ queryKey: ['conversation', id], queryFn: () => get<ConversationDetail>(`/conversations/${id}`), staleTime: 60_000 })) });
  const details = useMemo(() => new Map(convQ.flatMap((q) => (q.data ? [[q.data.conversation.id, q.data] as const] : []))), [convQ]);

  const rules = useRules(), personas = usePersonas(), suites = useSuites(), judge = useJudgeConfig(), budget = useBudgetActivities();
  const baselineEvent: RunEvent | undefined = [...r.events].reverse().find((e) => e.stage === 'baseline' && e.kind === 'stage_end');
  const coreLoading = !!runId && (r.loading || (!run && !r.error)) || roundQ.some((q) => q.isLoading) || regQ.some((q) => q.isLoading) || evalQ.some((q) => q.isLoading);

  return {
    run, events: r.events, error: r.error, notFound: r.notFound, live, refresh: r.refresh, coreLoading,
    roundRows, attempts, agents, agentList: agentList.data ?? [], releaseVersion, readiness: readiness.data ?? null,
    seeds, details, rules: rules.data ?? [], personas: personas.data ?? [], suites: suites.data ?? [],
    judge: judge.data ?? null, priced: Object.values(budget.data?.activities ?? {}).some((u) => u.usd > 0), pricingKnown: !!budget.data, calibrated: judge.data?.calibrated ?? false, baselineEvent,
  };
}
export type ReportData = ReturnType<typeof useReportData>;
