import { useEvalRun } from '../../api/hooks';
import type { AttemptSummary, Run, RoundSummary } from '../../api/types';
import { Card, Chip } from '../../components/ui';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';
import { cn } from '../../lib/cn';
import { GATE_TITLE, groupGateReasons, normalizeReasons } from './helpers';

const CHECKS: Array<[string, string]> = [
  ['JUDGE_UNCALIBRATED', 'Judge calibrated on human labels'],
  ['OVERALL_REGRESSION', 'Overall pass rate not worse than the original'],
  ['SEGMENT_REGRESSION', 'No group of conversations got worse'],
  ['OPEN_SEVERE_CLUSTER', 'No serious failure pattern left open'],
  ['SAVED_CASE_REGRESSED', 'Saved failing cases no longer fail'],
  ['GUARD_REGRESSED', 'Conversations that were safe are still safe'],
  ['EVAL_INCOMPLETE', 'Evaluation scored every item'],
];
const p1 = (x: number) => `${(x * 100).toFixed(1)}%`;

/** One row per gate rule: failed rows quote the gate's own reason text, passing rows say what was checked. Only shown for a gate that decided. */
export function GateChecks({ attempt }: { attempt: AttemptSummary }) {
  const g = attempt.gate;
  const ev = useEvalRun(g?.eval_run_id);
  if (!g || g.status === 'inconclusive') return null;
  const groups = groupGateReasons(normalizeReasons(g.reasons));
  const by = new Map(groups.map((x) => [x.code, x]));
  const known = new Set(CHECKS.map(([c]) => c));
  const rows = [...CHECKS, ...groups.filter((x) => x.code && !known.has(x.code)).map((x) => [x.code, GATE_TITLE[x.code] ?? x.code] as [string, string])];
  const overall = ev.data?.overall.find((m) => m.metric === 'pass_rate');
  const reg = attempt.regression;
  const evidence = (code: string): string => {
    const hit = by.get(code);
    if (hit) return [hit.title, ...hit.details.slice(0, 1)].join(' · ');
    if (code === 'OVERALL_REGRESSION' && overall) return `Pass rate ${p1(overall.candidate)} against ${p1(overall.baseline)} for the original (${overall.delta >= 0 ? '+' : '-'}${Math.abs(overall.delta * 100).toFixed(1)} pts, ${overall.n_pairs} paired conversations).`;
    if (code === 'GUARD_REGRESSED' && reg) return `${reg.newly_broken} newly broken after the patch.`;
    if (code === 'SAVED_CASE_REGRESSED' && reg) return `${reg.fixed} fixed, ${reg.still_failing} still failing in the regression replay.`;
    return 'The gate raised no reason for this check.';
  };
  const failed = rows.filter(([c]) => by.has(c)).length;
  return (
    <Card flush tag="Gate checks" tagTone={failed ? 'flagged' : 'good'} label={`${rows.length - failed} of ${rows.length} passed`}>
      <div className="overflow-x-auto">
        <table className={TABLE}>
          <thead><tr><th className={TH}>Check</th><th className={TH}>Evidence</th><th className={cn(TH, 'text-right')}>Result</th></tr></thead>
          <tbody>
            {rows.map(([code, name]) => {
              const bad = by.has(code);
              return (
                <tr key={code}>
                  <td className={cn(TD, 'font-semibold')}>{name}<span className="block font-mono text-[10.5px] font-normal uppercase tracking-[0.04em] text-ink-faint">{code}</span></td>
                  <td className={cn(TD, 'text-[12.5px] text-ink-soft')}>{evidence(code)}</td>
                  <td className={cn(TD, NUM)}><Chip tone={bad ? 'flagged' : 'good'}>{bad ? 'fail' : 'pass'}</Chip></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

/** Dark "CI step" card: the command a pipeline would run against this API and its exit code. Real: `jq -e` exits 1 when the test is false. */
export function CiStepCard({ run, round, attempt }: { run: Run; round: RoundSummary; attempt: AttemptSummary }) {
  const g = attempt.gate;
  const ri = run.rounds.findIndex((r) => r.round === round.round), ai = round.attempts.findIndex((a) => a.attempt === attempt.attempt);
  const pass = g?.status === 'pass';
  const groups = g ? groupGateReasons(normalizeReasons(g.reasons)) : [];
  return (
    <section className="overflow-hidden rounded-card border border-[#2a2d3a] bg-[#14151b] text-[#e8e9ee] shadow-card" aria-label="CI step and exit code">
      <header className="flex items-center justify-between border-b border-white/10 px-[18px] py-[11px]">
        <span className="font-mono text-[11px] font-semibold uppercase tracking-[0.08em] text-white/60">CI step</span>
        <span className="font-mono text-[11px] text-white/45">what a pipeline would run</span>
      </header>
      <pre tabIndex={0} className="m-0 overflow-x-auto whitespace-pre-wrap break-all px-[18px] py-4 font-mono text-[12px] leading-[1.7]">
        <span className="text-white/50">$ </span>curl -s $ARENA/runs/{run.id} | jq -e '.rounds[{ri}].attempts[{ai}].gate.status == "pass"'{'\n'}
        <span className={pass ? 'text-[#5dd39e]' : 'text-[#ff8a80]'}>{g ? (pass ? 'true' : 'false') : 'null'}</span>
        {!pass && groups.slice(0, 3).map((x, i) => <span key={i} className="block text-white/55"># blocked by: {x.title}</span>)}
        {'\n'}<span className="text-white/50">exit code </span><span className={cn('font-semibold', pass ? 'text-[#5dd39e]' : 'text-[#ff8a80]')}>{g && pass ? 0 : 1}</span>
      </pre>
      <p className="m-0 border-t border-white/10 px-[18px] py-2.5 text-[11.5px] leading-snug text-white/50">The gate runs inside the arena service and stores its result on the run. A release pipeline can read the same field; a non-zero exit means do not ship{g ? '' : ' (no gate result yet)'}.</p>
    </section>
  );
}
