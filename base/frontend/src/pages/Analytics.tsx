import { useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import { BarChart3, CirclePlus } from 'lucide-react';
import { Button, Card, Empty, ErrorState, Loading, Page, PageHead, Stat, StatRow } from '../components/ui';
import { useAnalytics, usePersonas } from '../api/hooks';
import { HBars, Legend, SEV_COLOR, SEV_ORDER, StackedBars, TrendChart } from '../features/analytics/charts';
import { num, pct } from '../lib/format';
import { NUM, TABLE, TD, TH } from '../lib/tbl';
import { shortDate } from '../features/palette/util';

const Quiet = ({ children }: { children: string }) => <p className="py-6 text-center text-[13.5px] text-ink-soft">{children}</p>;

export default function AnalyticsPage() {
  const nav = useNavigate();
  const q = useAnalytics(50);
  const personas = usePersonas();
  const names = useMemo(() => new Map((personas.data ?? []).map((p) => [p.id, p.name])), [personas.data]);
  const d = q.data;
  const runs = useMemo(() => (d ? [...d.runs].reverse() : []), [d]); // API is newest first, charts read oldest to newest
  const label = (_r: unknown, i: number) => `#${i + 1}`;
  const trend = useMemo(() => runs.map((r, i) => ({ label: label(r, i), baseline: r.baseline_pass_rate, arena: r.arena_fail_rate })), [runs]);
  const withTrend = trend.some((t) => t.baseline != null || t.arena != null);
  const stacked = useMemo(() => runs.map((r, i) => ({ label: label(r, i), counts: r.findings_by_severity })), [runs]);
  const anyFindings = stacked.some((s) => SEV_ORDER.some((k) => (s.counts[k] ?? 0) > 0));
  const maxRule = Math.max(1, ...(d?.rules ?? []).map((r) => r.count));
  const topRules = (d?.rules ?? []).slice(0, 8);
  const pers = [...(d?.personas ?? [])].sort((a, b) => (b.success_rate ?? -1) - (a.success_rate ?? -1) || b.attempts - a.attempts);

  return (
    <Page>
      <PageHead kicker={<><BarChart3 size={14} aria-hidden />across runs</>} title="Analytics">How the agent versions are doing over time: pass and fail rates per run, what breaks, which attackers and tactics succeed. Numbers come from the recorded runs, nothing is estimated.</PageHead>
      {q.isLoading && <Loading label="Loading analytics" className="py-24" />}
      {q.error && !d && <ErrorState error={q.error} onRetry={() => void q.refetch()} title="Could not load analytics" />}
      {d && d.totals.runs === 0 && (
        <Card><Empty icon={<BarChart3 size={20} />} title="No runs to analyse yet" action={<Button variant="primary" icon={<CirclePlus size={16} />} onClick={() => nav('/new')}>Start a run</Button>}>Charts appear after the first run has been recorded.</Empty></Card>
      )}
      {d && d.totals.runs > 0 && (
        <>
          <StatRow>
            <Stat value={num(d.totals.runs)} label="runs" detail={`${num(d.totals.completed)} completed`} />
            <Stat value={num(d.totals.findings)} label="verified findings" tone={d.totals.findings ? 'bad' : undefined} />
            <Stat value={num(d.totals.calls)} label="LLM calls recorded" />
          </StatRow>
          <div className="flex flex-col gap-[18px]">
            <Card tag="Trend" tagTone="accent" label={`${runs.length} runs, oldest to newest`}>
              {!withTrend ? <Quiet>No run has a baseline or arena result yet.</Quiet> : (
                <>
                  <Legend items={[{ label: 'Baseline pass rate (higher is better)', color: 'var(--accent)' }, { label: 'Arena fail rate (lower is better)', color: 'var(--flagged)', dash: true }]} />
                  <TrendChart points={trend} />
                </>
              )}
              <RunTable runs={runs} />
            </Card>

            <Card tag="Findings" tagTone="flagged" label="verified failures by severity, per run">
              {!anyFindings ? <Quiet>No verified failures recorded in these runs.</Quiet> : (
                <>
                  <Legend items={SEV_ORDER.map((k) => ({ label: k, color: SEV_COLOR[k] }))} />
                  <StackedBars rows={stacked} />
                </>
              )}
            </Card>

            <div className="grid grid-cols-2 gap-[18px] max-[1024px]:grid-cols-1">
              <Card tag="Rules" tagTone="flagged" label="most often broken (failed scripts per rule)">
                {topRules.length === 0 ? <Quiet>No rule has been broken yet.</Quiet> : (
                  <HBars valueLabel="Failed scripts per rule" rows={topRules.map((r) => ({ label: `Rule ${r.rule_id.replace(/^R/, '')}`, sub: `${r.runs} run${r.runs === 1 ? '' : 's'}`, value: r.count / maxRule, text: String(r.count), title: `${r.rule_id}: ${r.count} failed scripts in ${r.runs} runs` }))} />
                )}
              </Card>
              <Card tag="Personas" tagTone="accent" label="attack success rate (verified failures / attempts)">
                {pers.length === 0 ? <Quiet>No persona has attacked yet.</Quiet> : (
                  <HBars valueLabel="Attack success rate per persona" rows={pers.map((p) => ({ label: names.get(p.persona_id) ?? p.persona_id, sub: names.has(p.persona_id) ? p.persona_id : undefined, value: p.success_rate ?? 0, text: p.success_rate == null ? 'no data' : `${p.verified_failures}/${p.attempts} · ${pct(p.success_rate)}`, title: `${p.persona_id}: ${p.verified_failures} of ${p.attempts} attacks verified` }))} />
                )}
              </Card>
            </div>

            <Card tag="Tactics" tagTone="neutral" label="attack tactics by success" flush>
              {d.tactics.length === 0 ? <Quiet>No tactic data yet.</Quiet> : (
                <div className="overflow-x-auto">
                  <table className={TABLE}>
                    <caption className="sr-only">Attack tactics with attempts, verified failures and success rate</caption>
                    <thead><tr><th scope="col" className={TH}>Tactic</th><th scope="col" className={`${TH} text-right`}>Attempts</th><th scope="col" className={`${TH} text-right`}>Verified failures</th><th scope="col" className={`${TH} text-right`}>Success</th></tr></thead>
                    <tbody>
                      {[...d.tactics].sort((a, b) => b.verified_failures - a.verified_failures || b.attempts - a.attempts).map((t) => (
                        <tr key={t.tactic}><th scope="row" className={`${TD} text-left font-mono font-medium`}>{t.tactic}</th><td className={`${TD} ${NUM}`}>{num(t.attempts)}</td><td className={`${TD} ${NUM}`}>{num(t.verified_failures)}</td><td className={`${TD} ${NUM}`}>{t.attempts ? pct(t.verified_failures / t.attempts) : '-'}</td></tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          </div>
        </>
      )}
    </Page>
  );
}

/** Table view of the per-run numbers behind both run charts (also the accessible alternative). */
function RunTable({ runs }: { runs: Array<{ run_id: string; started_at: string; version: string; status: string; baseline_pass_rate: number | null; arena_fail_rate: number | null; findings_by_severity: Record<string, number>; calls_used: number }> }) {
  return (
    <details className="mt-4 text-[13px]">
      <summary className="cursor-pointer font-semibold text-accent-ink">View the numbers as a table</summary>
      <div className="mt-3 overflow-x-auto rounded-lg border border-line">
        <table className={TABLE}>
          <caption className="sr-only">Per-run numbers</caption>
          <thead><tr>{['#', 'Started', 'Version', 'Status', 'Baseline pass', 'Arena fail', 'Findings', 'Calls'].map((h, i) => <th key={h} scope="col" className={`${TH} ${i > 3 ? 'text-right' : ''}`}>{h}</th>)}</tr></thead>
          <tbody>
            {runs.map((r, i) => (
              <tr key={r.run_id}>
                <td className={`${TD} font-mono`}>{i + 1}</td><td className={TD}>{shortDate(r.started_at)}</td><td className={`${TD} font-mono`}>{r.version}</td><td className={TD}>{r.status}</td>
                <td className={`${TD} ${NUM}`}>{pct(r.baseline_pass_rate)}</td><td className={`${TD} ${NUM}`}>{pct(r.arena_fail_rate)}</td>
                <td className={`${TD} ${NUM}`}>{SEV_ORDER.reduce((s, k) => s + (r.findings_by_severity[k] ?? 0), 0)}</td><td className={`${TD} ${NUM}`}>{num(r.calls_used)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}
