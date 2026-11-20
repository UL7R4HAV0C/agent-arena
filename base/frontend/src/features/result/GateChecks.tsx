import type { AttemptSummary, Run, RoundSummary } from '../../api/types';
import { Card, Chip, Empty, Loading } from '../../components/ui';
import { useGate } from './insights';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';
import { cn } from '../../lib/cn';
import { groupGateReasons, normalizeReasons, tidy } from './helpers';


/** One row per gate check from GET /runs/{id}/gate: evidence, threshold and pass/fail as the gate decided them. */
export function GateChecks({ runId, attempt, round }: { runId: string; attempt: AttemptSummary; round: RoundSummary }) {
  const q = useGate(runId, round.round, attempt.attempt);
  if (!attempt.gate || attempt.gate.status === 'inconclusive') return null;
  if (q.isLoading) return <Card tag="Gate checks"><Loading label="Loading gate checks" /></Card>;
  const checks = q.data?.checks ?? [];
  if (q.error || !checks.length) return <Card tag="Gate checks"><Empty compact title="No per-check detail">The server returned no checks for this attempt.</Empty></Card>;
  const failed = checks.filter((c) => c.state === 'fail').length;
  return (
    <Card flush tag="Gate checks" tagTone={failed ? 'flagged' : 'good'} label={`${checks.filter((c) => c.state === 'pass').length} of ${checks.length} passed`}>
      <div className="overflow-x-auto">
        <table className={TABLE}>
          <thead><tr><th className={TH}>Check</th><th className={TH}>Evidence</th><th className={cn(TH, 'text-right')}>Result</th></tr></thead>
          <tbody>
            {checks.map((c) => (
              <tr key={c.id}>
                <td className={cn(TD, 'font-semibold')}>{c.label}<span className="block text-[11px] font-normal text-ink-faint" title="threshold">{c.threshold}</span></td>
                <td className={cn(TD, 'text-[12.5px] text-ink-soft')}>{tidy(c.evidence)}</td>
                <td className={cn(TD, NUM)}><Chip tone={c.state === 'pass' ? 'good' : c.state === 'fail' ? 'flagged' : 'amber'}>{c.state === 'undetermined' ? 'unknown' : c.state}</Chip></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

/** Dark "CI step" card: the command a pipeline would run against this API and its exit code. Real: `jq -e` exits 1 when the test is false. */
export function CiStepCard({ run, round, attempt }: { run: Run; round: RoundSummary; attempt: AttemptSummary }) {
  const g = attempt.gate;
  const srv = useGate(run.id, round.round, attempt.attempt).data;
  const ri = run.rounds.findIndex((r) => r.round === round.round), ai = round.attempts.findIndex((a) => a.attempt === attempt.attempt);
  const pass = srv?.exit_code != null ? srv.exit_code === 0 : g?.status === 'pass';
  const groups = g ? groupGateReasons(normalizeReasons(g.reasons)) : [];
  return (
    <section className="overflow-hidden rounded-card border border-[#2a2d3a] bg-[#14151b] text-[#e8e9ee] shadow-card" aria-label="CI step and exit code">
      <header className="flex items-center justify-between border-b border-white/10 px-[18px] py-[11px]">
        <span className="font-mono text-[11px] font-semibold uppercase tracking-[0.08em] text-white/60">CI step</span>
        <span className="font-mono text-[11px] text-white/45">what a pipeline would run</span>
      </header>
      <pre tabIndex={0} className="m-0 overflow-x-auto whitespace-pre-wrap break-all px-[18px] py-4 font-mono text-[12px] leading-[1.7]">
        {srv?.command && <><span className="text-white/50">$ </span>{srv.command}{'\n'}</>}<span className="text-white/50">$ </span>curl -s $ARENA/runs/{run.id} | jq -e '.rounds[{ri}].attempts[{ai}].gate.status == "pass"'{'\n'}
        <span className={pass ? 'text-[#5dd39e]' : 'text-[#ff8a80]'}>{g ? (pass ? 'true' : 'false') : 'null'}</span>
        {!pass && groups.slice(0, 3).map((x, i) => <span key={i} className="block text-white/55"># blocked by: {x.title}</span>)}
        {'\n'}<span className="text-white/50">exit code </span><span className={cn('font-semibold', pass ? 'text-[#5dd39e]' : 'text-[#ff8a80]')}>{srv?.exit_code ?? (g && pass ? 0 : 1)}</span>
      </pre>
      <p className="m-0 border-t border-white/10 px-[18px] py-2.5 text-[11.5px] leading-snug text-white/50">The gate runs inside the arena service and stores its result on the run. A release pipeline can read the same field; a non-zero exit means do not ship{g ? '' : ' (no gate result yet)'}.</p>
    </section>
  );
}
