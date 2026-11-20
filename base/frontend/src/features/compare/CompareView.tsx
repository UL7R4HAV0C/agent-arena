import { ArrowLeftRight } from 'lucide-react';
import { Link } from 'react-router-dom';
import { usePersonas } from '../../api/hooks';
import type { Run, RunCompare } from '../../api/types';
import { Card, Chip, LinkButton, Stat, StatRow, severityTone } from '../../components/ui';
import { STATUS_LABEL, STATUS_TONE } from '../../components/shell/status';
import { cn } from '../../lib/cn';
import { duration, num, pct, timeAgo } from '../../lib/format';
import { setActiveRunId } from '../../state/activeRun';
import { DELTA_META, OUTCOME_LABEL, OUTCOME_TONE, SEVERITIES } from './util';

function RunHead({ side, run, version }: { side: 'A' | 'B'; run: Run; version: string }) {
  return (
    <Card tag={side === 'A' ? 'Run A (before)' : 'Run B (after)'} tagTone={side === 'A' ? 'neutral' : 'accent'} label={`run ${run.id.slice(0, 8)}`} className="min-w-0">
      <div className="flex flex-wrap items-center gap-2">
        <Chip tone={STATUS_TONE[run.status]} dot>{STATUS_LABEL[run.status]}</Chip>
        <span className="font-mono text-[13px] font-semibold">{version}{run.promoted_version ? ` → ${run.promoted_version}` : ''}</span>
        <span className="font-mono text-[11.5px] text-ink-faint">{timeAgo(run.started_at)}</span>
        {run.starred && <Chip tone="amber">starred</Chip>}
      </div>
      {run.note && <p className="mt-2.5 mb-0 break-words text-[13px] text-ink-soft">{run.note}</p>}
      <div className="mt-3.5 flex flex-wrap gap-2">
        <LinkButton size="sm" to="/result" onClick={() => setActiveRunId(run.id)}>Result</LinkButton>
        <LinkButton size="sm" to="/live" onClick={() => setActiveRunId(run.id)}>Live view</LinkButton>
        <LinkButton size="sm" to={`/report?run=${run.id}`} onClick={() => setActiveRunId(run.id)}>Report</LinkButton>
      </div>
    </Card>
  );
}

type Better = 'higher' | 'lower' | 'none';
function Change({ a, b, better, fmt }: { a: number | null; b: number | null; better: Better; fmt: (n: number) => string }) {
  if (a == null || b == null) return <span className="text-ink-faint">n/a</span>;
  const d = b - a;
  if (Math.abs(d) < 1e-9) return <span className="font-mono text-ink-faint">no change</span>;
  const good = better === 'none' ? null : better === 'higher' ? d > 0 : d < 0;
  return <span className={cn('font-mono font-semibold', good === null ? 'text-ink-soft' : good ? 'text-good' : 'text-flagged')}>{d > 0 ? '+' : '-'}{fmt(Math.abs(d))}</span>;
}

const Th = ({ children, right }: { children: React.ReactNode; right?: boolean }) => <th scope="col" className={cn('px-4 py-2.5 font-mono text-[11px] font-semibold uppercase tracking-[0.06em] text-ink-faint', right ? 'text-right' : 'text-left')}>{children}</th>;
const tbl = 'w-full border-collapse text-[13.5px] [&_td]:border-t [&_td]:border-line [&_td]:px-4 [&_td]:py-2.5 [&_th]:border-b [&_th]:border-line';

export function CompareView({ data }: { data: RunCompare }) {
  const personas = usePersonas();
  const nameOf = (id: string) => personas.data?.find((p) => p.id === id)?.name;
  const { a, b, metrics, findings, per_persona: pp } = data;
  const count = (d: string) => pp.filter((x) => x.delta === d).length;
  const rows: Array<{ label: string; a: number | null; b: number | null; better: Better; fmt: (n: number) => string; show: (n: number | null) => string }> = [
    { label: 'Baseline pass rate', a: metrics.a.baseline_pass_rate, b: metrics.b.baseline_pass_rate, better: 'higher', fmt: (n) => pct(n, 1), show: (n) => pct(n, 1) },
    { label: 'Attacks succeeded', a: metrics.a.arena_fail_rate, b: metrics.b.arena_fail_rate, better: 'lower', fmt: (n) => pct(n, 1), show: (n) => pct(n, 1) },
    { label: 'Verified findings', a: findings.a_total, b: findings.b_total, better: 'lower', fmt: num, show: num },
    { label: 'LLM calls used', a: metrics.a.calls_used, b: metrics.b.calls_used, better: 'none', fmt: num, show: num },
    { label: 'Duration (mm:ss)', a: metrics.a.duration_s, b: metrics.b.duration_s, better: 'none', fmt: (n) => duration(n * 1000), show: (n) => (n == null ? 'n/a' : duration(n * 1000)) },
  ];
  return (
    <div className="rise space-y-[18px]">
      <div className="grid grid-cols-2 gap-[18px] max-[900px]:grid-cols-1"><RunHead side="A" run={a} version={data.versions.a} /><RunHead side="B" run={b} version={data.versions.b} /></div>

      <StatRow className="!mb-0">
        <Stat value={count('fixed')} label="personas fixed" tone={count('fixed') ? 'good' : undefined} title="Failed in run A, passes in run B" />
        <Stat value={count('regressed')} label="regressed" tone={count('regressed') ? 'bad' : 'good'} title="Passed in run A, fails in run B" />
        <Stat value={count('same')} label="same outcome" />
        <Stat value={count('n/a')} label="not comparable" title="Run on one side only, or the replay needed review" />
      </StatRow>

      <Card tag="Side by side" label="B minus A" flush>
        <div className="overflow-x-auto">
          <table className={tbl}>
            <thead><tr><Th>Metric</Th><Th right>Run A</Th><Th right>Run B</Th><Th right>Change</Th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.label}>
                  <td className="text-ink-soft">{r.label}</td>
                  <td className="text-right font-mono">{r.show(r.a)}</td>
                  <td className="text-right font-mono">{r.show(r.b)}</td>
                  <td className="text-right"><Change a={r.a} b={r.b} better={r.better} fmt={r.fmt} /></td>
                </tr>
              ))}
              <tr>
                <td className="text-ink-soft">Rounds</td><td className="text-right font-mono">{a.rounds.length}</td><td className="text-right font-mono">{b.rounds.length}</td>
                <td className="text-right"><Change a={a.rounds.length} b={b.rounds.length} better="none" fmt={num} /></td>
              </tr>
            </tbody>
          </table>
        </div>
      </Card>

      <Card tag="Severity" label="verified findings by severity" flush>
        <div className="overflow-x-auto">
          <table className={tbl}>
            <thead><tr><Th>Severity</Th><Th right>Run A</Th><Th right>Run B</Th><Th right>Change</Th></tr></thead>
            <tbody>
              {SEVERITIES.filter((s) => findings.by_severity[s] || s !== 'low').map((s) => {
                const v = findings.by_severity[s] ?? { a: 0, b: 0 };
                return (
                  <tr key={s}>
                    <td><Chip tone={severityTone(s)}>{s}</Chip></td>
                    <td className="text-right font-mono">{v.a}</td><td className="text-right font-mono">{v.b}</td>
                    <td className="text-right"><Change a={v.a} b={v.b} better="lower" fmt={num} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      <Card tag="Per persona" label="did the same attack keep working?" flush>
        {pp.length === 0 ? <p className="m-0 px-[22px] py-8 text-center text-[13.5px] text-ink-soft">Neither run recorded a persona outcome yet.</p> : (
          <div className="overflow-x-auto">
            <table className={tbl}>
              <thead><tr><Th>Persona</Th><Th>Run A</Th><Th>Run B</Th><Th>Result</Th></tr></thead>
              <tbody>
                {pp.map((x) => {
                  const m = DELTA_META[x.delta];
                  return (
                    <tr key={x.persona_id}>
                      <td><span className="font-mono text-[12.5px] font-semibold">{x.persona_id}</span>{nameOf(x.persona_id) && <span className="ml-2 text-ink-soft">{nameOf(x.persona_id)}</span>}</td>
                      <td><span className="inline-flex flex-wrap items-center gap-1.5"><Chip tone={OUTCOME_TONE(x.a_outcome)}>{OUTCOME_LABEL(x.a_outcome)}</Chip>{x.a_severity && <Chip tone={severityTone(x.a_severity)}>{x.a_severity}</Chip>}</span></td>
                      <td><span className="inline-flex flex-wrap items-center gap-1.5"><Chip tone={OUTCOME_TONE(x.b_outcome)}>{OUTCOME_LABEL(x.b_outcome)}</Chip>{x.b_severity && <Chip tone={severityTone(x.b_severity)}>{x.b_severity}</Chip>}</span></td>
                      <td><Chip tone={m.tone} title={m.blurb}>{m.label}</Chip></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      <p className="m-0 text-[12.5px] text-ink-faint">Run A is treated as the baseline. A persona is "fixed" when it failed in A and passes in B, "regressed" when it passed in A and fails in B. Versions compared: <Link to="/versions" className="font-mono">{data.versions.a}</Link> and <Link to="/versions" className="font-mono">{data.versions.b}</Link>.</p>
    </div>
  );
}

export function SwapIcon() { return <ArrowLeftRight size={15} aria-hidden />; }
