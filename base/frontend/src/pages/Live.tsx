import { Link, useNavigate } from 'react-router-dom';
import { ArrowRight, Activity, CirclePlus, Gavel, History } from 'lucide-react';
import { Button, Card, Chip, Empty, ErrorState, Loading, Page, PageHead, Stat, StatRow } from '../components/ui';
import { settleStageStates } from '../features/live/timeline';
import { WorkflowChart } from '../components/WorkflowChart';
import { STATUS_LABEL, STATUS_TONE, tickerText } from '../components/shell/status';
import { useRun } from '../api/runStore';
import { TERMINAL_RUN_STATUSES } from '../api/types';
import { startReplay, stopReplay, useReplayClock, useReplayFrame } from '../features/replay/store';
import { useActiveRunId } from '../state/activeRun';
import { duration, num } from '../lib/format';
import { ARENA_CAP_TIP, callSplit } from '../lib/calls';
import { NO_PRICE_TEXT, NO_PRICE_TIP } from '../lib/cost';
import { RunStepper } from '../features/result/RunStepper';
import { BudgetBinding } from '../features/settings/BudgetBinding';
import { NextCycleCard } from '../features/decision/NextCycleCard';
import { ArenaStrip } from '../features/live/ArenaStrip';
import { BaselinePanel } from '../features/live/BaselinePanel';
import { EventLog } from '../features/live/EventLog';
import { CoachCard } from '../features/coach/CoachCard';
import { PhaseTimeline } from '../features/live/PhaseTimeline';
import { CapStopBanner } from '../features/live/CapStopBanner';
import { RunControls } from '../features/live/RunControls';
import { useNow } from '../features/live/useNow';

/** current_attempt is reset to 0 when a run ends: show the last attempt that actually ran. */
const lastAttempt = (run: { rounds?: Array<{ attempts: Array<{ attempt: number }> }> }) => run.rounds?.[run.rounds.length - 1]?.attempts.at(-1)?.attempt ?? null;

export default function LivePage() {
  const nav = useNavigate();
  const { runId, loading: runsLoading } = useActiveRunId();
  const r = useRun(runId, { replay: true });
  const run = r.run;
  const realNow = useNow(r.isLive && !r.replaying);
  const clk = useReplayClock();
  const rf = useReplayFrame();
  // in a replay the clock is the recording's own wall clock, so elapsed times and the phase timeline follow the scrubber
  const now = r.replaying && r.events.length ? new Date(r.events[0].ts).getTime() + clk.tReal * 1000 : realNow;
  const canReplay = !!r.realRun && TERMINAL_RUN_STATUSES.includes(r.realRun.status);

  if (!runId) {
    return (
      <Page>
        <PageHead title="Live run">Watch the loop work in real time.</PageHead>
        <div className="rise">
          {runsLoading ? <Card><Loading label="Looking for runs" /></Card> : (
            <Card>
              <Empty icon={<Activity size={20} />} title="No run in progress" action={<Button variant="primary" icon={<CirclePlus size={16} />} onClick={() => nav('/new')}>Start a new run</Button>}>
                Start a run to watch the baseline conversations stream in, then the arena, judge, patch and gate.
              </Empty>
            </Card>
          )}
        </div>
      </Page>
    );
  }
  if (!run) {
    return (
      <Page>
        <PageHead title="Live run" />
        <div className="rise"><Card>{r.error && !r.notFound ? <ErrorState error={r.error} onRetry={r.refresh} title="Could not load this run" /> : r.notFound ? <Empty title="That run no longer exists" action={<Button variant="primary" onClick={() => nav('/new')}>Start a new run</Button>}>The selected run id is not known to the server.</Empty> : <Loading label="Loading run" />}</Card></div>
      </Page>
    );
  }

  const end = run.ended_at ? new Date(run.ended_at).getTime() : now;
  const started = new Date(run.started_at).getTime();
  const elapsed = Number.isFinite(started) ? duration(end - started) : '-';
  const rounds = run.config?.rounds;
  const lineage = run.current_version !== run.start_version ? `${run.start_version} → ${run.current_version}` : run.start_version;
  const calls = callSplit(run);
  const dec = r.pendingDecision;

  return (
    <Page>
      <PageHead kicker={<>{r.replaying && <Chip tone="amber" icon={<History size={11} />}>Replay</Chip>}<Chip tone={STATUS_TONE[run.status]} dot live={run.status === 'running' && !r.replaying}>{STATUS_LABEL[run.status]}</Chip><span className="normal-case tracking-normal text-ink-soft">{run.start_version}</span></>} title="Live run"
        actions={canReplay ? <Button variant={r.replaying ? 'primary' : 'ghost'} icon={<History size={15} />} aria-pressed={r.replaying} onClick={() => (r.replaying ? stopReplay() : startReplay(run.id))}
          title={r.replaying ? 'Back to the stored result of this run' : 'Play this finished run back from its recorded events'}>{r.replaying ? 'Replaying' : 'Replay'}</Button> : undefined}>
        {r.replaying ? `Replaying the recording of run ${run.id.slice(0, 8)}: nothing here is live. ${tickerText(run, r.events)}` : tickerText(run, r.events)}
      </PageHead>

      <RunStepper />

      {r.error && <p role="alert" className="mb-4 rounded-chip border border-line bg-flagged-tint px-3.5 py-2 text-[13px] text-flagged">Lost contact with the server ({r.error.message}). Showing the last data; retrying every few seconds.</p>}

      <CapStopBanner run={run} events={r.events} />

      <StatRow className="rise">
        <Stat tone="accent" value={`${Math.max(1, run.current_round)}${rounds ? `/${rounds}` : ''}`} label="Round" detail={`attempt ${Math.max(1, run.current_attempt)}`} />
        <Stat value={lineage} label="Version" />
        {r.replaying
          ? <Stat value={`${r.events.length}`} label="recorded events" detail={`of ${rf.data?.events.length ?? '?'} in the recording`} />
          : <Stat value={num(calls.total)} label="LLM calls, whole run" title={ARENA_CAP_TIP} detail="all activities" />}
        {!r.replaying && run.tokens_total != null && <Stat value={num(run.tokens_total)} label="tokens, whole run" title={`Cost: ${NO_PRICE_TEXT} (${NO_PRICE_TIP}); tokens are what the run really used`} />}
        {!r.replaying && calls.arena != null && <Stat tone={calls.over ? 'bad' : undefined} value={`${num(calls.arena)}${calls.cap ? ` / ${num(calls.cap)}` : ''}`} label="arena cap used" title={ARENA_CAP_TIP} detail={calls.cap ? 'attack conversations only' : 'attack conversations'} />}
        <Stat value={elapsed} label="elapsed" />
        <Stat tone={run.status === 'completed' ? 'good' : ['failed', 'killed'].includes(run.status) ? 'bad' : undefined} value={STATUS_LABEL[run.status]} label="status" />
      </StatRow>

      {dec && dec.kind === 'next_cycle' && !r.replaying && (
        <div className="mb-[18px]"><NextCycleCard run={run} decision={dec} round={dec.round} verdict={dec.gate?.status === 'inconclusive' ? 'inconclusive' : 'fail'} events={r.events} onDone={r.refresh} /></div>
      )}
      {dec && !(dec.kind === 'next_cycle' && !r.replaying) && (
        <div className="mb-[18px]">
          <Card armed={false} className="border-accent/40" tag={r.replaying ? 'A decision was needed here' : 'Your decision is needed'} tagTone="amber" label={dec.kind === 'baseline_low' ? 'baseline pass rate is low' : `patch ${dec.patch_version ?? ''}`}>
            <div className="flex flex-wrap items-center gap-4">
              <span className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-amber-tint text-amber"><Gavel size={20} /></span>
              <p className="min-w-[240px] flex-1 text-[14px] text-ink-soft">
                {r.replaying
                  ? 'In the recording the run paused here for a human decision. The replay applies the recorded decision by itself when it reaches it: it never sends anything.'
                  : dec.kind === 'baseline_low' ? 'The golden pass rate is below your threshold. The run is paused until you choose to continue or stop.' : 'The blue team proposed a prompt patch. The run is paused until you approve it, edit it or reject it.'}
              </p>
              {!r.replaying && <Link to="/decision" className="inline-flex items-center gap-2 rounded-btn bg-accent px-[18px] py-2.5 text-sm font-semibold text-white no-underline shadow-primary">Review and decide <ArrowRight size={16} /></Link>}
            </div>
          </Card>
        </div>
      )}

      {!r.replaying && !TERMINAL_RUN_STATUSES.includes(run.status) && <div className="mb-[18px]"><RunControls run={run} refresh={r.refresh} /></div>}

      <div className="rise mb-[18px] flex flex-col gap-[18px]">
        <Card tag="Workflow" tagTone="accent" label="click a step to learn more">
          <WorkflowChart runId={run.id} events={r.events} stageStates={settleStageStates(r.stageStates)} activeStage={r.activeStage} round={r.round} attempt={r.attempt || lastAttempt(run)} runStatus={run.status} />
        </Card>
        <BaselinePanel run={run} events={r.events} awaitingBaseline={dec?.kind === 'baseline_low'} />
        <ArenaStrip byPersona={r.byPersona} progress={r.arenaProgress} round={r.round} />
        <PhaseTimeline run={run} events={r.events} now={now} />
        {!r.replaying && <CoachCard runId={run.id} />}
      </div>
      {r.lastError && run.status !== 'completed' && <p role="alert" className="mb-[18px] rounded-chip border border-line bg-flagged-tint px-3.5 py-2.5 text-[13px] text-flagged"><b>Last error:</b> {r.lastError}</p>}
      {!r.replaying && <div className="mb-[18px]"><BudgetBinding runId={run.id} /></div>}
      <EventLog events={r.events} />
    </Page>
  );
}
