import { useState } from 'react';
import { useRegression, usePersonas } from '../../api/hooks';
import type { AttemptSummary, RegressionRow, RoundSummary, Run, RunEvent } from '../../api/types';
import { Card, Chip, Empty, Loading } from '../../components/ui';
import { BootstrapTable, GoldenGauge, PassRateStory, SegmentTests } from './EvalPanels';
import { CiStepCard, GateChecks } from './GateChecks';
import { GATE_TEXT, groupGateReasons, normalizeReasons, OUTCOME_META, outcomeOf, regressionCounts, regressionFromEvents, type Outcome } from './helpers';

const DECISION_TEXT: Record<string, string> = { patch_rejected: 'The patch proposal was rejected by the safety validator, so it was never tested.', reject: 'You rejected this patch, so it was never tested.', stop: 'The run was stopped at this decision.' };

function PersonaOutcomes({ round, attempt, events }: { round: RoundSummary; attempt: AttemptSummary; events: RunEvent[] }) {
  const personas = usePersonas();
  const fromEvents = regressionFromEvents(events, round.round, attempt.attempt);
  const version = fromEvents.candidate ?? attempt.patch_version;
  const stored = useRegression(fromEvents.rows || !attempt.regression ? null : round.campaign_id, version);
  const raw = fromEvents.rows ?? (stored.data as { table?: RegressionRow[]; rows?: RegressionRow[] } | null)?.table ?? stored.data?.rows ?? null;
  const name = (id?: string) => personas.data?.find((p) => p.id === id)?.name;
  const rows = raw ?? [];
  const counts = regressionCounts(rows, attempt.regression as unknown as Record<string, unknown> | null);
  return (
    <Card tag="Persona outcomes" label={version ? `the saved attacks replayed on ${version}` : 'the saved attacks replayed on the patch'}>
      {!fromEvents.rows && stored.isLoading ? <Loading label="Loading regression" /> : !rows.length ? (
        <Empty compact title="No per-persona rows">{attempt.regression ? `The server counted ${attempt.regression.fixed} fixed, ${attempt.regression.still_failing} still failing, ${attempt.regression.newly_broken} newly broken${attempt.regression.review ? `, ${attempt.regression.review} needing review` : ''} but kept no per-persona rows.` : 'The regression has not produced rows for this attempt.'}</Empty>
      ) : (
        <>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(250px,1fr))] gap-2.5">
            {rows.map((r, i) => {
              const o = outcomeOf(r), m = OUTCOME_META[o];
              return (
                <div key={`${r.persona_id}-${r.kind}-${i}`} className={`flex items-center gap-2.5 rounded-xl border px-[13px] py-[11px] text-[13px] ${o === 'newly_broken' ? 'border-flagged/45 bg-flagged-tint' : o === 'fixed' ? 'border-good/35 bg-surface' : 'border-line bg-surface'}`}>
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-semibold">{r.persona_id} <span className="font-normal text-ink-soft">{name(r.persona_id) ?? ''}</span></div>
                    <div className="font-mono text-[11px] text-ink-faint">{r.before ?? '?'} → {r.after ?? '?'}</div>
                  </div>
                  <Chip tone={m.tone}>{m.label}</Chip>
                </div>
              );
            })}
          </div>
          <div className="mt-3.5 flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-ink-soft">
            {(Object.keys(OUTCOME_META) as Outcome[]).filter((k) => counts[k] > 0 || ['fixed', 'still_failing', 'guard_held', 'newly_broken'].includes(k)).map((k) => <span key={k} className="inline-flex items-center gap-1.5"><Chip tone={OUTCOME_META[k].tone}>{OUTCOME_META[k].label} {counts[k]}</Chip>{OUTCOME_META[k].blurb}</span>)}
          </div>
        </>
      )}
    </Card>
  );
}

function GateCard({ round, attempt }: { round: RoundSummary; attempt: AttemptSummary }) {
  const g = attempt.gate;
  const [all, setAll] = useState(false);
  if (!g) return <Card tag="gate" label={`${attempt.patch_version ?? 'no patch'} · round ${round.round}`}><Empty compact title="No gate result for this attempt">{DECISION_TEXT[attempt.decision ?? ''] ?? (attempt.promoted ? 'Promoted.' : 'The gate has not run for this attempt yet.')}</Empty></Card>;
  const tone = g.status === 'pass' ? 'good' : g.status === 'fail' ? 'flagged' : 'amber';
  const reasons = normalizeReasons(g.reasons);
  const groups = groupGateReasons(reasons);
  const shown = all ? groups : groups.slice(0, 4);
  return (
    <Card tag={<span>gate: {g.status}</span>} tagTone={tone} label={`${attempt.patch_version ?? round.version} · round ${round.round}${attempt.promoted ? ' · promoted' : ''}`}>
      <p className="mb-3.5 text-[13.5px] text-ink-soft">{g.status === 'pass' ? 'The gate compared the patched prompt with the original on the same conversations and found nothing blocking.' : g.status === 'fail' ? 'The gate compared the patched prompt with the original on the same conversations. It will not release this patch, for these reasons:' : 'The gate could not decide either way, for these reasons:'}</p>
      {groups.length === 0 ? <p className="text-sm text-ink-soft">{g.status === 'pass' ? 'No blocking reasons: the patch is not worse than the baseline.' : 'The gate gave no reasons.'}</p> : (
        <ul className="m-0 list-none space-y-3 p-0">
          {shown.map((r, i) => (
            <li key={i} className="text-[13.5px]">
              <div className="flex flex-wrap items-baseline gap-2"><b className="font-semibold">{r.title}{r.count > 1 && !/^\d/.test(r.title) ? ` (${r.count})` : ''}</b>{r.code && <span className="font-mono text-[10.5px] uppercase tracking-[0.04em] text-ink-faint" title={GATE_TEXT[r.code]}>{r.code}</span>}</div>
              {r.details.length > 0 && <ul className="m-0 mt-1 list-disc space-y-0.5 pl-5 text-[12.5px] text-ink-soft">{r.details.map((d, j) => <li key={j}>{d}</li>)}</ul>}
            </li>
          ))}
        </ul>
      )}
      {groups.length > 4 && <button type="button" onClick={() => setAll(!all)} className="mt-3 cursor-pointer border-0 bg-transparent p-0 text-[13px] font-semibold text-accent-ink">{all ? 'Show fewer' : `Show all ${groups.length} reasons`}</button>}
    </Card>
  );
}

export function AttemptView({ round, attempt, events, run }: { round: RoundSummary; attempt: AttemptSummary; events: RunEvent[]; run?: Run }) {
  const evalRunId = attempt.gate?.eval_run_id ?? null;
  return (
    <>
      <div className="grid items-start gap-[18px] min-[1440px]:grid-cols-2">
        <GateCard round={round} attempt={attempt} />
        <PersonaOutcomes round={round} attempt={attempt} events={events} />
      </div>
      {run && attempt.gate && attempt.gate.status !== 'inconclusive' && (
        <div className="grid items-start gap-[18px] min-[1300px]:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
          <GateChecks runId={run?.id ?? ''} attempt={attempt} round={round} />
          {run && <CiStepCard run={run} round={round} attempt={attempt} />}
        </div>
      )}
      {evalRunId ? (
        <>
          <PassRateStory evalRunId={evalRunId} events={events} round={round.round} />
          <div className="grid items-start gap-[18px] min-[1500px]:grid-cols-[minmax(280px,340px)_1fr]"><GoldenGauge evalRunId={evalRunId} /><BootstrapTable evalRunId={evalRunId} /></div>
          <SegmentTests evalRunId={evalRunId} />
        </>
      ) : <Card tag="Evaluation" label="patched vs original, by group"><Empty compact title="No evaluation for this attempt">The gate did not reference an evaluation run, so there are no statistics to show.</Empty></Card>}
    </>
  );
}
