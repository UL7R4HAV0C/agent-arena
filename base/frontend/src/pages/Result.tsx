import { useEffect, useMemo, useState } from 'react';
import { FileText, Flag, Hourglass } from 'lucide-react';
import { useRun } from '../api/runStore';
import { useRuns } from '../api/hooks';
import { CompareWith } from '../features/notes/CompareWith';
import { RunNote, StarButton } from '../features/notes/RunNotes';
import { Card, LinkButton, Chip, Empty, ErrorState, Loading, Page, PageHead, Segmented, Stat, StatRow } from '../components/ui';
import { pct } from '../lib/format';
import { useActiveRunId } from '../state/activeRun';
import { AttemptView } from '../features/result/AttemptView';
import { patchRejection, rejectionText } from '../features/result/helpers';
import { RunStepper } from '../features/result/RunStepper';
import { attemptVerdict } from '../features/result/verdict';
import { CapStopBanner } from '../features/live/CapStopBanner';
import { VerdictBanner } from '../components/VerdictBanner';
import { NextCycleCard } from '../features/decision/NextCycleCard';
import { NextRoundCard, PendingCard, ReadinessCard } from '../features/result/Branch';

export default function ResultPage() {
  const { runId, loading } = useActiveRunId();
  const r = useRun(runId);
  const run = r.run;
  const meta = useRuns().data?.find((x) => x.id === runId);
  const rounds = useMemo(() => run?.rounds ?? [], [run?.rounds]);
  const [pickRound, setPickRound] = useState<number | null>(null);
  const [pickAttempt, setPickAttempt] = useState<number | null>(null);
  useEffect(() => { setPickRound(null); setPickAttempt(null); }, [runId]);

  const last = rounds[rounds.length - 1];
  const round = rounds.find((x) => x.round === pickRound) ?? last;
  const attempt = round ? round.attempts.find((a) => a.attempt === pickAttempt) ?? round.attempts[round.attempts.length - 1] : undefined;
  const isLast = !!round && round.round === last?.round;
  const maxRounds = run?.config.rounds ?? 0;
  const version = run ? run.promoted_version ?? last?.version ?? run.current_version : null;

  const head = (actions?: React.ReactNode) => <PageHead kicker={<><Chip tone="blue" dot>Blue team</Chip><span>gate</span></>} title="Round result and release" actions={<>{actions}{runId && <CompareWith runId={runId} />}{runId && <LinkButton to={`/report?run=${runId}`} size="sm" icon={<FileText size={14} />}>Report</LinkButton>}</>}>Did the patch fix the attackers without breaking anything? The gate decides, then a clear next step follows.</PageHead>;

  if (loading || (runId && r.loading && !run)) return <Page>{head()}<Card><Loading label="Loading the run" /></Card></Page>;
  if (!runId) return <Page>{head()}<Card><Empty icon={<Flag size={20} />} title="No round result yet" action={<LinkButton to="/new" variant="primary">Start a new run</LinkButton>}>After the first round finishes regression and evaluation, the outcome per persona, the statistical gate and the next step appear here.</Empty></Card></Page>;
  if (r.error && !run) return <Page>{head()}<Card><ErrorState error={r.error} onRetry={r.refresh} /></Card></Page>;
  if (!run || !round) return <Page>{head()}<Card><Empty icon={<Hourglass size={20} />} title="Round 1 is still in progress" action={<LinkButton to="/live">Watch it live</LinkButton>}>Results appear once the first round has been judged{run?.status ? ` (the run is ${run.status})` : ''}.</Empty></Card></Page>;

  const actions = (rounds.length > 1 || round.attempts.length > 1) && (
    <div className="flex flex-wrap items-center gap-3">
      {rounds.length > 1 && <Segmented<string> label="Round" value={String(round.round)} onChange={(v) => { setPickRound(Number(v)); setPickAttempt(null); }} items={rounds.map((x) => ({ key: String(x.round), label: `Round ${x.round}` }))} />}
      {round.attempts.length > 1 && <Segmented<string> label="Patch attempt" value={String(attempt?.attempt)} onChange={(v) => setPickAttempt(Number(v))} items={round.attempts.map((a) => ({ key: String(a.attempt), label: `${a.patch_version ?? `attempt ${a.attempt}`} ${a.gate ? (a.gate.status === 'pass' ? '✓' : '✗') : ''}` }))} />}
    </div>
  );

  const baseEv = [...r.events].reverse().find((e) => e.stage === 'baseline' && e.kind === 'stage_end');
  const basePass = typeof baseEv?.payload.pass_rate === 'number' ? baseEv.payload.pass_rate : null;
  const baseDetail = typeof baseEv?.payload.n_judged === 'number' ? `${String(baseEv.payload.n_passed ?? 0)} of ${baseEv.payload.n_judged} before any patch` : 'before any patch';
  const live = r.isLive;
  let branch;
  if (!isLast) branch = <NextRoundCard round={round} nextRound={round.round + 1} />;
  else if (live) {
    branch = round.round < maxRounds
      ? <PendingCard title="Round in progress">{`This is the latest round. Round ${round.round} of ${maxRounds} is not finished or the next one has not started. The next step appears when the run moves on.`}</PendingCard>
      : <PendingCard title="Release step pending">The last configured round is finishing. The readiness card appears when the run ends.</PendingCard>;
  } else if (version) branch = <ReadinessCard version={version} run={run} events={r.events} />;

  return (
    <Page>
      {head(actions || undefined)}
      <RunStepper />
      <CapStopBanner run={run} events={r.events} className="mb-[18px]" />
      <div className="rise space-y-[18px]">
        {(() => { const v = attemptVerdict(run, round, attempt); return <VerdictBanner kind={v.kind} subject={`${v.subject}${run.promoted_version ? ` · promoted ${run.promoted_version}` : ''}`} reason={v.reason} />; })()}
        {(() => { const v = attemptVerdict(run, round, attempt); return isLast && (v.kind === 'fail' || v.kind === 'inconclusive') && !r.replaying && <NextCycleCard run={run} decision={r.pendingDecision} round={round.round} verdict={v.kind} events={r.events} onDone={r.refresh} />; })()}
        <div className="flex items-start gap-2 rounded-card border border-line bg-surface px-3 py-2.5"><StarButton runId={run.id} starred={!!meta?.starred} /><div className="min-w-0 flex-1 pt-1"><RunNote runId={run.id} note={meta?.note} /></div></div>
        <StatRow className="!mb-0">
          <Stat value={round.conversations} label="conversations" detail={`round ${round.round}`} />
          <Stat value={round.verified_failures} label="verified failures" tone={round.verified_failures ? 'bad' : 'good'} detail={round.severe_failures ? `${round.severe_failures} severe` : undefined} />
          <Stat value={pct(round.failure_rate)} label="attacks succeeded" tone={round.clean ? 'good' : undefined} />
          {basePass !== null && <Stat value={pct(basePass)} label={`${run.start_version} golden pass rate`} detail={baseDetail} title="Baseline check before any patch: golden (ordinary) conversations only. After-patch numbers are in the Pass rates card below." />}
          <Stat value={round.clean_streak} label="clean streak" title="Rounds in a row with no verified failure. Release needs several." detail={round.clean ? 'this round clean' : undefined} />
        </StatRow>
        {round.attempts.map((a) => { const rs = patchRejection(r.events, round.round, a.attempt) ?? (a.decision === ('patch_rejected' as string) ? [] : null); return rs && (
          <Card key={`rej-${a.attempt}`} tag="Patch rejected" tagTone="flagged" label={`attempt ${a.attempt} · round ${round.round}`}><p className="m-0 text-[13.5px]"><b>{rejectionText(a.attempt, rs)}</b> It was never tested, so there is no regression or evaluation for that attempt.</p></Card>
        ); })}
        {attempt ? <AttemptView key={`${round.round}-${attempt.attempt}`} round={round} attempt={attempt} events={r.events} run={run} /> : (
          <Card tag="No patch this round" label={`round ${round.round} · ${round.version}`}><p className="text-sm text-ink-soft">{round.clean ? 'The round was clean: the attackers found no verified failures, so no patch, regression or gate was needed.' : 'No patch attempt was recorded for this round (the patch may have been rejected or not started yet).'}</p></Card>
        )}
        {branch}
      </div>
    </Page>
  );
}
