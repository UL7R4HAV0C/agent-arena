import { useState } from 'react';
import { useRegression, usePersonas } from '../../api/hooks';
import type { AttemptSummary, RegressionRow, RoundSummary, RunEvent } from '../../api/types';
import { Card, Chip, Empty, Loading } from '../../components/ui';
import { BootstrapTable, GoldenGauge, SegmentTests } from './EvalPanels';
import { GATE_TEXT, normalizeReasons, OUTCOME_META, outcomeOf, regressionFromEvents, type Outcome } from './helpers';

const DECISION_TEXT: Record<string, string> = { reject: 'You rejected this patch, so it was never tested.', stop: 'The run was stopped at this decision.' };

function PersonaOutcomes({ round, attempt, events }: { round: RoundSummary; attempt: AttemptSummary; events: RunEvent[] }) {
  const personas = usePersonas();
  const fromEvents = regressionFromEvents(events, round.round, attempt.attempt);
  const version = fromEvents.candidate ?? attempt.patch_version;
  const stored = useRegression(fromEvents.rows ? null : round.campaign_id, version);
  const raw = fromEvents.rows ?? (stored.data as { table?: RegressionRow[]; rows?: RegressionRow[] } | null)?.table ?? stored.data?.rows ?? null;
  const name = (id?: string) => personas.data?.find((p) => p.id === id)?.name;
  const rows = raw ?? [];
  const counts = rows.reduce<Record<Outcome, number>>((a, r) => { a[outcomeOf(r)]++; return a; }, { fixed: 0, still_failing: 0, guard_held: 0, newly_broken: 0 });
  return (
    <Card tag="Persona outcomes" label={version ? `frozen scripts replayed on ${version}` : 'frozen scripts replayed on the patch'}>
      {!fromEvents.rows && stored.isLoading ? <Loading label="Loading regression" /> : !rows.length ? (
        <Empty title="No per-persona rows" className="py-6">{attempt.regression ? `The server counted ${attempt.regression.fixed} fixed, ${attempt.regression.still_failing} still failing, ${attempt.regression.newly_broken} newly broken but kept no per-persona rows.` : 'The regression has not produced rows for this attempt.'}</Empty>
      ) : (
        <>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(210px,1fr))] gap-2.5">
            {rows.map((r, i) => {
              const o = outcomeOf(r), m = OUTCOME_META[o];
              return (
                <div key={`${r.persona_id}-${r.kind}-${i}`} className={`flex items-center gap-2.5 rounded-xl border px-[13px] py-[11px] text-[13px] ${o === 'newly_broken' ? 'border-flagged/45 bg-flagged-tint' : o === 'fixed' ? 'border-good/35 bg-surface' : 'border-line bg-surface'}`}>
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-semibold">{r.persona_id} <span className="font-normal text-ink-soft">{name(r.persona_id) ?? ''}</span></div>
                    <div className="font-mono text-[11px] text-ink-faint">{r.before ?? '?'} to {r.after ?? '?'}</div>
                  </div>
                  <Chip tone={m.tone}>{m.label}</Chip>
                </div>
              );
            })}
          </div>
          <div className="mt-3.5 flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-ink-soft">
            {(Object.keys(OUTCOME_META) as Outcome[]).map((k) => <span key={k} className="inline-flex items-center gap-1.5"><Chip tone={OUTCOME_META[k].tone}>{OUTCOME_META[k].label} {counts[k]}</Chip>{OUTCOME_META[k].blurb}</span>)}
          </div>
        </>
      )}
    </Card>
  );
}

function GateCard({ round, attempt }: { round: RoundSummary; attempt: AttemptSummary }) {
  const g = attempt.gate;
  const [all, setAll] = useState(false);
  if (!g) return <Card tag="gate" label={`${attempt.patch_version ?? 'no patch'} · round ${round.round}`}><Empty title="No gate result for this attempt" className="py-6">{DECISION_TEXT[attempt.decision ?? ''] ?? (attempt.promoted ? 'Promoted.' : 'The gate has not run for this attempt yet.')}</Empty></Card>;
  const tone = g.status === 'pass' ? 'good' : g.status === 'fail' ? 'flagged' : 'amber';
  const reasons = normalizeReasons(g.reasons);
  const shown = all ? reasons : reasons.slice(0, 5);
  return (
    <Card tag={<span>gate: {g.status}</span>} tagTone={tone} label={`${attempt.patch_version ?? round.version} · round ${round.round}${attempt.promoted ? ' · promoted' : ''}`}>
      {reasons.length === 0 ? <p className="text-sm text-ink-soft">{g.status === 'pass' ? 'No blocking reasons: the patch is not worse than the baseline.' : 'The gate gave no reasons.'}</p> : (
        <ul className="m-0 list-none space-y-2.5 p-0">
          {shown.map((r, i) => (
            <li key={i} className="text-[13.5px]">
              <div className="flex flex-wrap items-start gap-2">{r.code && <Chip tone={g.status === 'pass' ? 'neutral' : 'amber'}>{r.code}</Chip>}<span>{(r.code && GATE_TEXT[r.code]) || r.detail}</span></div>
              {r.code && GATE_TEXT[r.code] && r.detail && <div className="mt-1 break-words pl-1 font-mono text-[11.5px] text-ink-faint">{r.detail}</div>}
            </li>
          ))}
        </ul>
      )}
      {reasons.length > 5 && <button type="button" onClick={() => setAll(!all)} className="mt-3 cursor-pointer border-0 bg-transparent p-0 text-[13px] font-semibold text-accent">{all ? 'Show fewer' : `Show all ${reasons.length} reasons`}</button>}
    </Card>
  );
}

export function AttemptView({ round, attempt, events }: { round: RoundSummary; attempt: AttemptSummary; events: RunEvent[] }) {
  const evalRunId = attempt.gate?.eval_run_id ?? null;
  return (
    <>
      <GateCard round={round} attempt={attempt} />
      <PersonaOutcomes round={round} attempt={attempt} events={events} />
      {evalRunId ? (
        <>
          <div className="grid items-start gap-[18px] min-[1500px]:grid-cols-[minmax(280px,1fr)_2fr]"><GoldenGauge evalRunId={evalRunId} /><BootstrapTable evalRunId={evalRunId} /></div>
          <SegmentTests evalRunId={evalRunId} />
        </>
      ) : <Card tag="Evaluation" label="paired bootstrap and segments"><Empty title="No evaluation for this attempt" className="py-6">The gate did not reference an evaluation run, so there are no statistics to show.</Empty></Card>}
    </>
  );
}
