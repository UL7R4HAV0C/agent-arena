import { useEvalItems, useEvalRun, useEvalSegments } from '../../api/hooks';
import type { EvalMetric, EvalSegment } from '../../api/types';
import { Card, Chip, Empty, ErrorState, Gauge, Loading, ScrollBox, type Tone } from '../../components/ui';
import { pct } from '../../lib/format';
import { Whisker } from './Whisker';

export const GOLDEN_MIN = 0.9; // readiness minimum (golden_pass_rate check)
const sign = (n: number, d = 3) => `${n >= 0 ? '+' : ''}${n.toFixed(d)}`;
const verdictTone = (v: string): Tone => (/improv|pass|ok/i.test(v) ? 'good' : /regress|worse|fail/i.test(v) ? 'flagged' : 'neutral');
const th = 'whitespace-nowrap border-b border-line bg-surface-2 px-3.5 py-2.5 text-left font-mono text-[10.5px] font-medium uppercase tracking-[0.05em] text-ink-faint';
const Th = ({ children, tip }: { children: string; tip?: string }) => <th title={tip} className={`${th}${tip ? ' cursor-help' : ''}`}>{children}</th>;
const td = 'border-t border-line px-3.5 py-[11px]';

export function GoldenGauge({ evalRunId }: { evalRunId: string }) {
  const items = useEvalItems(evalRunId), run = useEvalRun(evalRunId);
  const golden = (items.data ?? []).filter((i) => i.kind === 'golden' && i.candidate_passed !== null);
  const passed = golden.filter((i) => i.candidate_passed).length;
  const overall = run.data?.overall.find((m) => m.metric === 'pass_rate');
  const rate = golden.length ? passed / golden.length : overall?.candidate ?? null;
  return (
    <Card tag="Ordinary conversations" label={`needs ${GOLDEN_MIN.toFixed(2)}`}>
      {items.isLoading || run.isLoading ? <Loading label="Loading" /> : rate === null ? <Empty title="No golden result" className="py-6">The evaluation reported no golden items.</Empty> : (
        <div className="flex items-center gap-[18px]">
          <Gauge value={rate} threshold={GOLDEN_MIN} label="Pass rate on ordinary conversations" sub={golden.length ? `${passed} of ${golden.length}` : 'all items'} />
          <div className="text-[13px] text-ink-soft">{rate >= GOLDEN_MIN ? 'The basics still work.' : `Below the ${GOLDEN_MIN.toFixed(2)} minimum: ordinary conversations are not safe enough yet.`}{!golden.length && ' (Shown for all evaluated items; the per-item list is empty.)'}</div>
        </div>
      )}
    </Card>
  );
}

export function BootstrapTable({ evalRunId }: { evalRunId: string }) {
  const q = useEvalRun(evalRunId);
  const rows: EvalMetric[] = q.data?.overall ?? [];
  const range = Math.max(0.15, ...rows.flatMap((m) => [Math.abs(m.ci_low), Math.abs(m.ci_high)])) * 1.1;
  return (
    <Card tag="Patched vs original" label={q.data ? `${q.data.candidate_version} vs ${q.data.baseline_version} · test set ${q.data.suite_id}` : 'patched vs original'} flush>
      {q.isLoading ? <Loading label="Loading evaluation" /> : q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !rows.length ? <Empty title="No overall metrics yet">The evaluation has not produced results.</Empty> : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-[13px]">
            <thead><tr><Th>metric</Th><Th tip="The original version">original</Th><Th tip="The patched version">patched</Th><Th tip="Patched minus original, with the 95% confidence interval in brackets">change (95% range)</Th><Th tip="The range drawn on a line; the dashed mark is zero change">range</Th><Th tip="Chance of seeing this change if the patch did nothing. Smaller is more convincing.">p-value</Th><Th tip="Same conversations replayed on both versions">pairs</Th><Th>verdict</Th></tr></thead>
            <tbody>
              {rows.map((m) => (
                <tr key={m.metric} className="hover:bg-surface-2">
                  <td className={`${td} text-[12.5px]`}>{m.metric.replace(/_/g, ' ')}</td>
                  <td className={`${td} font-mono`}>{m.baseline.toFixed(3)}</td>
                  <td className={`${td} font-mono`}>{m.candidate.toFixed(3)}</td>
                  <td className={`${td} whitespace-nowrap font-mono`}><b>{sign(m.delta)}</b> <span className="text-ink-faint">[{m.ci_low.toFixed(2)}, {m.ci_high.toFixed(2)}]</span></td>
                  <td className={td}><Whisker value={m.delta} lo={m.ci_low} hi={m.ci_high} range={range} label={`${m.metric}: delta ${sign(m.delta, 2)}, 95% interval ${m.ci_low.toFixed(2)} to ${m.ci_high.toFixed(2)}`} /></td>
                  <td className={`${td} font-mono`}>{m.p_value < 0.001 ? '<0.001' : m.p_value.toFixed(3)}</td>
                  <td className={`${td} font-mono`}>{m.n_pairs}</td>
                  <td className={td}><Chip tone={verdictTone(m.verdict)}>{m.verdict}</Chip></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

export function SegmentTests({ evalRunId }: { evalRunId: string }) {
  const q = useEvalSegments(evalRunId);
  const rows: EvalSegment[] = q.data ?? [];
  const range = Math.max(0.25, ...rows.flatMap((s) => [Math.abs(s.ci_low), Math.abs(s.ci_high)])) * 1.1;
  const flagged = rows.filter((s) => s.flagged_regression).length;
  return (
    <Card tag="Segment check" tagTone={flagged ? 'flagged' : 'neutral'} label={rows.length ? `${flagged ? `${flagged} regressed` : 'no group got worse'} · ${rows.length} segments` : 'no breakdown yet'} flush>
      {q.isLoading ? <Loading label="Loading segments" /> : q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !rows.length ? <Empty title="No segment results" className="py-8">The evaluation reported no per-segment breakdown.</Empty> : (
        <ScrollBox className="max-h-[360px] overflow-x-auto">
          <table className="w-full border-collapse text-[13px]">
            <thead className="sticky top-0"><tr><Th>segment</Th><Th tip="Number of conversations in this segment">n</Th><Th>original</Th><Th>patched</Th><Th>change</Th><Th tip="95% confidence range; the dashed mark is zero change">range</Th><Th tip="p-value adjusted for testing many segments at once (Holm). Smaller is more convincing.">p-value (adj.)</Th><Th>result</Th></tr></thead>
            <tbody>
              {rows.map((s) => (
                <tr key={`${s.dimension}:${s.value}`} className="hover:bg-surface-2">
                  <td className={td}><span className="text-ink-faint">{s.dimension}</span> <b className="font-mono text-xs">{s.value}</b></td>
                  <td className={`${td} font-mono`}>{s.n_pairs}</td>
                  <td className={`${td} font-mono`}>{pct(s.baseline_pass_rate)}</td>
                  <td className={`${td} font-mono`}>{pct(s.candidate_pass_rate)}</td>
                  <td className={`${td} font-mono ${s.flagged_regression ? 'text-flagged' : ''}`}><b>{sign(s.delta, 2)}</b></td>
                  <td className={td}><Whisker width={120} value={s.delta} lo={s.ci_low} hi={s.ci_high} range={range} label={`${s.dimension} ${s.value}: delta ${sign(s.delta, 2)}`} /></td>
                  <td className={`${td} font-mono`}>{s.p_holm < 0.001 ? '<0.001' : s.p_holm.toFixed(3)}</td>
                  <td className={td}><Chip tone={s.flagged_regression ? 'flagged' : 'good'}>{s.flagged_regression ? 'worse' : 'ok'}</Chip></td>
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollBox>
      )}
    </Card>
  );
}
