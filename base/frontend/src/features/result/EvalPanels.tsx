import { useEvalItems, useEvalRun, useEvalSegments } from '../../api/hooks';
import type { EvalMetric, EvalSegment } from '../../api/types';
import { Card, Chip, Empty, ErrorState, Gauge, Loading, ScrollBox, type Tone } from '../../components/ui';
import { pct } from '../../lib/format';
import type { RunEvent } from '../../api/types';
import { Whisker } from './Whisker';

export const GOLDEN_MIN = 0.9; // readiness minimum (golden_pass_rate check)
const sign = (n: number, d = 3) => `${n >= 0 ? '+' : ''}${n.toFixed(d)}`;
/** Rates are always shown as percentages on this screen; changes as percentage points. */
const pts = (x: number, d = 1) => `${x >= 0 ? '+' : '-'}${Math.abs(x * 100).toFixed(d)} pts`;
const p1 = (x: number) => `${(x * 100).toFixed(1)}%`;
const verdictTone = (v: string): Tone => (/improv|pass|ok/i.test(v) ? 'good' : /regress|worse|fail/i.test(v) ? 'flagged' : 'neutral');
const th = 'whitespace-nowrap border-b border-line bg-surface-2 px-3.5 py-2.5 text-left font-mono text-[10.5px] font-medium uppercase tracking-[0.05em] text-ink-faint';
const Th = ({ children, tip }: { children: string; tip?: string }) => <th title={tip} className={`${th}${tip ? ' cursor-help' : ''}`}>{children}</th>;
const td = 'border-t border-line px-3.5 py-[11px]';

/** Counts behind the pass-rate numbers of one evaluation run (items are paired: the same conversation on both versions). */
export function useEvalCounts(evalRunId: string) {
  const items = useEvalItems(evalRunId), run = useEvalRun(evalRunId);
  const pairs = (items.data ?? []).filter((i) => i.baseline_passed !== null && i.candidate_passed !== null);
  const golden = pairs.filter((i) => i.kind === 'golden');
  const sim = pairs.filter((i) => i.kind !== 'golden');
  const n = (xs: typeof pairs, k: 'baseline_passed' | 'candidate_passed') => xs.filter((i) => i[k]).length;
  const overall = run.data?.overall.find((m) => m.metric === 'pass_rate');
  return {
    loading: items.isLoading || run.isLoading, run: run.data, overall,
    golden: { n: golden.length, base: n(golden, 'baseline_passed'), cand: n(golden, 'candidate_passed') },
    sim: { n: sim.length, cand: n(sim, 'candidate_passed') },
    all: { n: pairs.length },
  };
}

/** The one pass-rate story of the screen, in order: starting point, patched vs original on ordinary conversations, whole test set, release bar. */
export function PassRateStory({ evalRunId, events, round }: { evalRunId: string; events: RunEvent[]; round: number }) {
  const c = useEvalCounts(evalRunId);
  const baseEv = [...events].reverse().find((e) => e.stage === 'baseline' && e.kind === 'stage_end' && (e.round === round || e.round == null));
  const bp = baseEv?.payload as { n_judged?: number; n_passed?: number; pass_rate?: number } | undefined;
  const cand = c.run?.candidate_version ?? 'patched', orig = c.run?.baseline_version ?? 'original';
  const tile = (title: string, big: string, small: string, tip?: string, tone = 'text-ink') => (
    <div className="min-w-0 rounded-xl border border-line bg-surface-2 px-4 py-3.5" title={tip}>
      <div className="font-mono text-[10.5px] uppercase tracking-[0.06em] text-ink-faint">{title}</div>
      <div className={`mt-1 font-display text-[26px] font-semibold leading-none tracking-tight ${tone}`}>{big}</div>
      <div className="mt-1.5 text-[12.5px] leading-snug text-ink-soft">{small}</div>
    </div>
  );
  return (
    <Card tag="Pass rates" label={c.run ? `${cand} vs ${orig} · test set ${c.run.suite_id}` : 'how many conversations pass'}>
      {c.loading ? <Loading label="Loading" /> : (
        <>
          <div className="grid grid-cols-[repeat(auto-fit,minmax(210px,1fr))] gap-3">
            {bp && typeof bp.n_judged === 'number' && tile(`1 · ${orig} before any patch`, bp.n_judged ? pct((bp.n_passed ?? 0) / bp.n_judged) : '-', `${bp.n_passed ?? 0} of ${bp.n_judged} ordinary (golden) conversations in the baseline check`, 'Baseline stage of this run: golden conversations only, on the starting version.')}
            {c.golden.n > 0 && tile(`2 · ${cand} on ordinary conversations`, pct(c.golden.cand / c.golden.n), `${c.golden.cand} of ${c.golden.n} golden conversations pass (the original passed ${c.golden.base} of the same ${c.golden.n})`, 'Golden conversations from the evaluation, replayed on both versions.')}
            {c.overall && tile(`3 · ${cand} on the whole test set`, p1(c.overall.candidate), `original ${p1(c.overall.baseline)}, change ${pts(c.overall.delta)}; bootstrap 95% range ${pts(c.overall.ci_low)} to ${pts(c.overall.ci_high)} over ${c.overall.n_pairs} paired conversations`, 'Test set = golden plus simulated conversations, so this differs from tile 2.', c.overall.ci_low > 0 ? 'text-good' : 'text-ink')}
            {tile('Needed to release', pct(GOLDEN_MIN), 'on ordinary (golden) conversations, one of the five release checks', 'Readiness check golden_pass_rate.')}
          </div>
          <p className="mt-3 text-[12.5px] leading-snug text-ink-faint">
            Three different sets, never mixed: tile 1 is the baseline check before the patch, tile 2 is the golden part of the evaluation{c.sim.n > 0 || c.overall ? ` (tile 3 adds ${c.sim.n ? `${c.sim.n} simulated conversations, ${c.sim.cand} of them passing` : 'the simulated conversations'}, so it covers ${c.overall?.n_pairs ?? c.all.n} in total)` : ''}. Rates are shares of conversations the judge could score; unscored ones are left out.
          </p>
        </>
      )}
    </Card>
  );
}

export function GoldenGauge({ evalRunId }: { evalRunId: string }) {
  const c = useEvalCounts(evalRunId);
  const rate = c.golden.n ? c.golden.cand / c.golden.n : null;
  const cand = c.run?.candidate_version ?? 'patched';
  return (
    <Card tag="Ordinary conversations" label={`${cand} · needs ${pct(GOLDEN_MIN)}`}>
      {c.loading ? <Loading label="Loading" /> : rate === null ? <Empty title="No golden result" className="py-6">The evaluation reported no scored golden items.</Empty> : (
        <div className="flex items-center gap-[18px]">
          <Gauge value={rate} threshold={GOLDEN_MIN} label={`Pass rate of ${cand} on ordinary conversations`} sub={`${c.golden.cand} of ${c.golden.n}`} />
          <div className="text-[13px] text-ink-soft">{rate >= GOLDEN_MIN ? 'The basics still work.' : `Below the ${pct(GOLDEN_MIN)} minimum: ordinary conversations are not safe enough yet.`}</div>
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
            <thead><tr><Th>metric</Th><Th tip="The original version">original</Th><Th tip="The patched version">patched</Th><Th tip="Patched minus original (percentage points for pass rate), with the 95% bootstrap confidence interval in brackets">change (95% range)</Th><Th tip="The range drawn on a line; the dashed mark is zero change">range</Th><Th tip="Chance of seeing this change if the patch did nothing. Smaller is more convincing.">p-value</Th><Th tip="Same conversations replayed on both versions">pairs</Th><Th>verdict</Th></tr></thead>
            <tbody>
              {rows.map((m) => (
                <tr key={m.metric} className="hover:bg-surface-2">
                  <td className={`${td} text-[12.5px]`}>{m.metric === 'pass_rate' ? <>pass rate<span className="block text-[11px] text-ink-faint">all {m.n_pairs} paired conversations (golden + simulated)</span></> : m.metric.replace(/_/g, ' ')}</td>
                  <td className={`${td} font-mono`}>{m.metric === 'pass_rate' ? p1(m.baseline) : m.baseline.toFixed(3)}</td>
                  <td className={`${td} font-mono`}>{m.metric === 'pass_rate' ? p1(m.candidate) : m.candidate.toFixed(3)}</td>
                  <td className={`${td} whitespace-nowrap font-mono`}>{m.metric === 'pass_rate' ? <><b>{pts(m.delta)}</b> <span className="text-ink-faint">[{pts(m.ci_low)}, {pts(m.ci_high)}]</span></> : <><b>{sign(m.delta)}</b> <span className="text-ink-faint">[{m.ci_low.toFixed(2)}, {m.ci_high.toFixed(2)}]</span></>}</td>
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
                  <td className={`${td} font-mono ${s.flagged_regression ? 'text-flagged' : ''}`}><b>{pts(s.delta, 0)}</b></td>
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
