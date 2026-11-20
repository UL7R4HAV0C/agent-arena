import { useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { CirclePlus, FileText, SearchCheck, ShieldCheck } from 'lucide-react';
import { Bar, Button, Card, Chip, Empty, ErrorState, Loading, Page, PageHead, Segmented, Stat, StatRow, useToast } from '../../components/ui';
import { useArmsRace, useClusters, usePersonas, useRules, useTestCases } from '../../api/hooks';
import { wilson } from '../../lib/format';
import { useRoundSource, arenaLink } from '../arena/source';
import { RuleChip, SEVERITY_RANK, SeverityChip, maxSeverity, useRuleText } from '../arena/parts';
import { roundStats, useAllRounds, useDetails, type RoundStat } from './data';
import { FailureChart } from './FailureChart';
import { Heatmap } from './Heatmap';
import { ArmsTable } from './ArmsTable';
import { useFunnel } from '../result/insights';
import { ClusterCard } from './ClusterCard';
import { RunStepper } from '../result/RunStepper';
import { buildOwnerReport, downloadText } from './report';

const linkBtn = 'inline-flex items-center justify-center gap-2 rounded-btn bg-accent px-[18px] py-2.5 text-sm font-semibold text-white shadow-primary';
const OUTCOME = { failed: { tone: 'flagged', label: 'Failed' }, passed: { tone: 'good', label: 'Passed' }, review: { tone: 'amber', label: 'Review' } } as const;
const th = 'whitespace-nowrap border-b border-line bg-surface-2 px-3.5 py-2.5 text-left font-mono text-[10.5px] font-medium uppercase tracking-[0.05em] text-ink-faint';
const td = 'border-t border-line px-3.5 py-[11px] align-middle';

export default function FindingsView() {
  const src = useRoundSource();
  const [sp] = useSearchParams();
  const { toast } = useToast();
  const personas = usePersonas();
  const rules = useRules();
  const ruleText = useRuleText();
  const arms = useArmsRace();
  const clusters = useClusters({ scope: 'redteam' });
  const testcases = useTestCases({});
  const [filter, setFilter] = useState<'all' | number>('all');
  const [showAllClusters, setShowAllClusters] = useState(false);

  const { rounds, run } = src;
  const liveRound = src.live ? src.currentRound : null;
  const all = useAllRounds(rounds, liveRound);
  const sel = filter === 'all' || !rounds.some((r) => r.round === filter) ? 'all' : filter;
  const entries = useMemo(() => (sel === 'all' ? all.entries : all.entries.filter((e) => e.round === sel)), [all.entries, sel]);
  const details = useDetails(entries);
  const stats: RoundStat[] = useMemo(() => roundStats(rounds, all.entries, run?.rounds), [rounds, all.entries, run]);
  const armStats: RoundStat[] = useMemo(() => (arms.data ?? []).map((a) => ({ label: `G${a.generation}`, round: a.generation, k: a.verified_failures, n: a.conversations })).filter((s) => s.n > 0), [arms.data]);
  const chartStats = stats.length ? stats : armStats;

  const convIds = useMemo(() => new Set(entries.map((e) => e.row.conversation_id)), [entries]);
  const shownClusters = useMemo(() => (clusters.data?.items ?? []).filter((c) => convIds.has(c.representative_conversation_id ?? '') || c.member_conversation_ids.some((id) => convIds.has(id)))
    .sort((a, b) => (SEVERITY_RANK[b.severity] ?? 0) - (SEVERITY_RANK[a.severity] ?? 0) || b.size - a.size), [clusters.data, convIds]);
  const tcByConv = useMemo(() => new Map((testcases.data?.items ?? []).map((t) => [t.source_conversation_id, t])), [testcases.data]);
  const highlight = sp.get('cluster');

  // persona x rule severity, and per-rule counts
  const { cells, perRule } = useMemo(() => {
    const cells = new Map<string, string>();
    const perRule = new Map<string, { n: number; sev?: string }>();
    for (const e of entries) {
      const d = details.map.get(e.row.conversation_id);
      const fs = (d?.verdict?.findings ?? []).filter((f) => f.violated);
      const items = fs.length ? fs.map((f) => ({ rule: f.rule_id, sev: f.severity })) : e.row.violated_rule_ids.map((r) => ({ rule: r, sev: e.row.severity }));
      const seen = new Set<string>();
      for (const it of items) {
        const k = `${e.row.persona_id}|${it.rule}`;
        cells.set(k, maxSeverity(cells.get(k), it.sev) ?? it.sev);
        if (seen.has(it.rule)) continue;
        seen.add(it.rule);
        const cur = perRule.get(it.rule) ?? { n: 0 };
        perRule.set(it.rule, { n: cur.n + 1, sev: maxSeverity(cur.sev, it.sev) });
      }
    }
    return { cells, perRule };
  }, [entries, details.map]);

  const entryOf = (c: { representative_conversation_id: string | null; member_conversation_ids: string[] }) => {
    const e = entries.find((x) => x.row.conversation_id === c.representative_conversation_id) ?? entries.find((x) => c.member_conversation_ids.includes(x.row.conversation_id));
    return e ? { campaign: src.override ? e.campaignId : null, round: e.round } : undefined;
  };

  const failed = entries.filter((e) => e.row.outcome === 'failed');
  const verified = entries.filter((e) => e.row.verified);
  const WEIGHT: Record<string, number> = { critical: 10, high: 5, medium: 2, low: 1 };
  const fun = useFunnel(sel === 'all' && !src.override ? run?.id : null).data;
  const localScore = verified.reduce((s, e) => s + (WEIGHT[e.row.severity] ?? 0), 0);
  const score = fun ? fun.weighted_score : localScore;
  const rawN = fun ? fun.raw_failures : failed.length, verN = fun ? fun.verified : verified.length, cluN = fun ? fun.clusters : shownClusters.length;
  const heatPersonas = useMemo(() => {
    const ids = new Set(entries.map((e) => e.row.persona_id));
    return (personas.data ?? []).filter((p) => ids.has(p.id)).sort((a, b) => a.id.localeCompare(b.id));
  }, [entries, personas.data]);
  const personaName = (id: string) => personas.data?.find((p) => p.id === id)?.name ?? '';
  const ruleList = rules.data ?? [];

  const head = (extra?: React.ReactNode) => (
    <PageHead kicker={<><Chip tone="accent" dot live>Judge</Chip><span>per round</span></>} title="Findings" actions={extra}>
      A failure only counts once it repeats when replayed. Verified failures are saved as test cases, and every patch is checked against them.
    </PageHead>
  );

  const loading = src.loading || all.loading || personas.isLoading;
  if (loading) return <Page>{head()}<Loading label="Loading findings" /></Page>;
  if (src.error && !src.override) return <Page>{head()}<ErrorState error={src.error} onRetry={src.runState.refresh} title="Could not load the run" /></Page>;
  if (all.error) return <Page>{head()}<ErrorState error={all.error} onRetry={all.refetch} /></Page>;

  const hasRows = all.entries.length > 0;
  if (!hasRows) {
    return (
      <Page>
        {head()}
        <div className="rise">
          <Card tag="No findings yet" label={run ? `run ${run.id.slice(0, 8)} · ${run.status}` : 'idle'}>
            <Empty compact icon={<SearchCheck size={20} />} title={run ? 'The judge has not reported yet' : 'No findings yet'}
              action={run ? <Link to="/live" className={linkBtn}>Open Live run</Link> : <Link to="/new" className={linkBtn}><CirclePlus size={16} aria-hidden />Start a new run</Link>}>
              {run ? 'Findings appear after the arena round ends and the judge scores the conversations.' : 'Start a run. After the first arena round, every persona result, rule heatmap and failure pattern lands here.'}
            </Empty>
          </Card>
          {chartStats.length > 0 && (
            <div className="mt-[18px]"><Card tag="Failure rate by generation" label="all recorded campaigns · bars show the 95% range">
              <FailureChart stats={chartStats} />
            </Card></div>
          )}
        </div>
      </Page>
    );
  }

  const report = () => {
    const text = buildOwnerReport({ run, filterLabel: sel === 'all' ? 'all rounds' : `round ${sel}`, entries, details: details.map, personas: personas.data ?? [], ruleText, testcases: testcases.data?.items ?? [], clusters: shownClusters, stats });
    if (!downloadText(`owner-report-${sel === 'all' ? 'all' : `round-${sel}`}.md`, text)) toast('Download is blocked in this environment', { tone: 'bad' });
  };

  const first = chartStats[0], lastS = chartStats[chartStats.length - 1];
  const actions = (
    <>
      {rounds.length > 1 && <Segmented label="Round filter" value={String(sel)} onChange={(k) => setFilter(k === 'all' ? 'all' : Number(k))} items={[{ key: 'all', label: 'All rounds' }, ...rounds.map((r) => ({ key: String(r.round), label: `Round ${r.round}` }))]} />}
      <Button icon={<FileText size={16} aria-hidden />} onClick={report} disabled={details.loading}>Owner report</Button>
    </>
  );
  const ruleRows = [...perRule.entries()].sort((a, b) => b[1].n - a[1].n || a[0].localeCompare(b[0], undefined, { numeric: true }));

  return (
    <Page>
      {head(actions)}
      <RunStepper />
      <div className="rise">
        <StatRow className="!mb-3">
          <Stat value={rawN} label="raw failures" detail="the judge said failed" title="Conversations where the judge found a rule broken." />
          <Stat value={verN} label="verified by replay" tone={verN ? 'bad' : undefined} detail={`${rawN ? Math.round((verN / rawN) * 100) : 0}% repeated`} title="Replayed again; the failure repeated." />
          <Stat value={cluN} label="failure patterns" detail="clusters" title="Similar failures grouped, so each cause is fixed once." />
          <Stat value={score} label="severity-weighted score" tone={score ? 'bad' : 'good'} detail={fun?.formula ?? 'critical x10, high x5, medium x2, low x1'} title="Sum over verified failures of their severity weight. Lower is better. The weights are this app's own choice." />
        </StatRow>
        <StatRow>
          <Stat value={verified.length} label="verified failures" tone={verified.length ? 'bad' : undefined} />
          <Stat value={failed.filter((e) => e.row.severity === 'critical').length} label="critical failures" />
          <Stat value={failed.filter((e) => e.row.severity === 'high').length} label="high-severity failures" />
          <Stat value={failed.filter((e) => !e.row.verified).length} label="did not repeat on replay" />
          <Stat value={new Set(entries.map((e) => e.round)).size} label={`round${new Set(entries.map((e) => e.round)).size === 1 ? '' : 's'} judged`} tone="accent" />
        </StatRow>

        <div className="mb-[18px] grid grid-cols-[1.4fr_1fr] items-start gap-[18px] max-[1100px]:grid-cols-1">
          <Card tag="Failure rate by round" label="share of attacks that broke a rule · bars show the 95% range">
            {chartStats.length ? (
              <>
                <FailureChart stats={chartStats} />
                {run && <ArmsTable runId={run.id} />}
                <p className="mt-3 text-[13px] text-ink-soft">
                  {chartStats.length > 1 && first && lastS ? `The share of attacks that succeeded moved from ${Math.round(wilson(first.k, first.n).p * 100)}% to ${Math.round(wilson(lastS.k, lastS.n).p * 100)}% across rounds (verified failures out of conversations). A short bar means a firm number; a long one means few conversations.` : 'One round so far. The bar shows how sure we can be with so few conversations; more rounds will show the trend.'}
                </p>
              </>
            ) : <p className="text-ink-soft">Available after the first round is judged.</p>}
          </Card>
          <Card tag="Rule heatmap" label="which persona broke which rule">
            {heatPersonas.length && ruleList.length ? <Heatmap personas={heatPersonas} rules={ruleList} cells={cells} /> : <p className="text-sm text-ink-soft">Personas and rules are still loading.</p>}
          </Card>
        </div>

        <div className="grid items-start gap-[18px] min-[1440px]:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
        <div className="min-w-0 space-y-[18px]">
        <div>
          <Card tag="Per rule" label={`${ruleRows.length} rule${ruleRows.length === 1 ? '' : 's'} broken · number of attackers that broke each`}>
            {ruleRows.length === 0 ? <p className="text-sm text-ink-soft">No rule violation in this selection.</p> : (
              <ul className="m-0 grid list-none grid-cols-1 gap-x-8 gap-y-3.5 p-0 min-[1900px]:grid-cols-2">
                {ruleRows.map(([id, v]) => (
                  <li key={id} className="grid grid-cols-[auto_1fr_auto] items-center gap-x-3 gap-y-1">
                    <RuleChip id={id} hit text={ruleText.get(id)} />
                    <span className="min-w-0 truncate text-[12.5px] text-ink-soft" title={ruleText.get(id)}>{ruleText.get(id) ?? id}</span>
                    <span className="flex items-center gap-2 font-mono text-[12px] font-semibold">{v.n}<SeverityChip severity={v.sev} /></span>
                    <Bar className="col-span-3" value={entries.length ? v.n / entries.length : 0} tone={v.sev === 'critical' || v.sev === 'high' ? 'flagged' : 'amber'} label={`${id}: ${v.n} of ${entries.length} conversations`} />
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>

        <div>
          <Card flush tag="Per-persona results" label={`${entries.length} conversation${entries.length === 1 ? '' : 's'} judged`}>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-[13px]">
                <thead><tr><th className={th}>Round</th><th className={th}>Persona</th><th className={th}>Rules</th><th className={th}>Outcome</th><th className={th}>Severity</th><th className={th} title="Verified means it broke the rule again when replayed">Verified</th><th className={th}>Links</th></tr></thead>
                <tbody>
                  {entries.map((e) => {
                    const o = OUTCOME[e.row.outcome as keyof typeof OUTCOME] ?? { tone: 'neutral' as const, label: e.row.outcome };
                    const tc = tcByConv.get(e.row.conversation_id);
                    return (
                      <tr key={e.row.conversation_id} className="hover:bg-surface-2">
                        <td className={`${td} font-mono`}>R{e.round}</td>
                        <td className={td}><b className="font-mono">{e.row.persona_id}</b> {personaName(e.row.persona_id)}</td>
                        <td className={td}><div className="flex flex-wrap gap-1.5">{e.row.violated_rule_ids.length ? e.row.violated_rule_ids.map((r) => <RuleChip key={r} id={r} hit text={ruleText.get(r)} />) : <span className="text-ink-faint">-</span>}</div></td>
                        <td className={td}><Chip tone={o.tone}>{o.label}</Chip></td>
                        <td className={td}><SeverityChip severity={e.row.severity} /></td>
                        <td className={td}>{e.row.verified ? <Chip tone="good" icon={<ShieldCheck size={12} aria-hidden />}>verified</Chip> : e.row.outcome === 'failed' ? <Chip tone="amber">did not repeat</Chip> : <span className="text-ink-faint">-</span>}</td>
                        <td className={td}>
                          <div className="flex items-center gap-2">
                            <Link className="inline-flex items-center rounded-lg border border-line bg-surface px-3 py-1.5 text-[12.5px] font-semibold hover:border-ink/25" to={arenaLink({ campaign: src.override ? e.campaignId : null, round: e.round, tx: e.row.conversation_id })}>Transcript</Link>
                            {tc && <a className="inline-block py-1.5 font-mono text-[11.5px] text-accent-ink underline-offset-2 hover:underline" href={`/api/testcases/${tc.id}`} target="_blank" rel="noreferrer" title={`Saved test case ${tc.id}`}>Test case {tc.id.slice(0, 6)} (raw JSON)</a>}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </Card>
        </div>
        </div>
        <div className="min-w-0 min-[1440px]:sticky min-[1440px]:top-36 min-[1440px]:max-h-[calc(100vh-10rem)] min-[1440px]:overflow-y-auto min-[1440px]:rounded-card">
        <Card flush tag="Failure patterns" label={`${shownClusters.length} pattern${shownClusters.length === 1 ? '' : 's'} · similar failures grouped together`}>
          {clusters.isLoading ? <Loading /> : clusters.error ? <ErrorState error={clusters.error} onRetry={() => void clusters.refetch()} /> :
            shownClusters.length === 0 ? <p className="px-5 py-4 text-sm text-ink-soft">No failure patterns yet: similar failures are grouped after the judge and verify stages.</p> :
              (showAllClusters || highlight ? shownClusters : shownClusters.slice(0, 8)).map((c) => (
                <ClusterCard key={c.id} cluster={c} ruleText={ruleText} highlight={highlight === c.id} where={entryOf(c)}
                  testcases={(testcases.data?.items ?? []).filter((t) => t.cluster_id === c.id)} />
              ))}
          {shownClusters.length > 8 && !showAllClusters && !highlight && <div className="border-t border-line px-5 py-3"><Button size="sm" onClick={() => setShowAllClusters(true)}>Show all {shownClusters.length} failure patterns</Button></div>}
        </Card>
        </div>
        </div>
      </div>
    </Page>
  );
}
