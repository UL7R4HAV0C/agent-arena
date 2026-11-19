import { Link, useNavigate } from 'react-router-dom';
import { ArrowRight, Activity, CirclePlus, Gavel } from 'lucide-react';
import { Button, Card, Chip, Empty, ErrorState, Loading, Page, PageHead, Stat, StatRow } from '../components/ui';
import { settleStageStates } from '../features/live/timeline';
import { WorkflowChart } from '../components/WorkflowChart';
import { STATUS_LABEL, STATUS_TONE, tickerText } from '../components/shell/status';
import { useRun } from '../api/runStore';
import { useActiveRunId } from '../state/activeRun';
import { duration, num } from '../lib/format';
import { ArenaStrip } from '../features/live/ArenaStrip';
import { BaselinePanel } from '../features/live/BaselinePanel';
import { EventLog } from '../features/live/EventLog';
import { PhaseTimeline } from '../features/live/PhaseTimeline';
import { RunControls } from '../features/live/RunControls';
import { useNow } from '../features/live/useNow';

export default function LivePage() {
  const nav = useNavigate();
  const { runId, loading: runsLoading } = useActiveRunId();
  const r = useRun(runId);
  const run = r.run;
  const now = useNow(r.isLive);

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
  const cap = run.calls_cap || 0;
  const dec = r.pendingDecision;

  return (
    <Page>
      <PageHead kicker={<><Chip tone={STATUS_TONE[run.status]} dot live={run.status === 'running'}>{STATUS_LABEL[run.status]}</Chip><span className="normal-case tracking-normal text-ink-soft">{run.start_version}</span></>} title="Live run">
        {tickerText(run, r.events)}
      </PageHead>

      {r.error && <p role="alert" className="mb-4 rounded-chip border border-line bg-flagged-tint px-3.5 py-2 text-[13px] text-flagged">Lost contact with the server ({r.error.message}). Showing the last data; retrying every few seconds.</p>}

      <StatRow className="rise">
        <Stat tone="accent" value={`${Math.max(1, run.current_round)}${rounds ? `/${rounds}` : ''}`} label="Round" detail={`attempt ${Math.max(1, run.current_attempt)}`} />
        <Stat value={lineage} label="Version" />
        <Stat tone={cap && run.calls_used > cap * 0.85 ? 'bad' : undefined} value={num(run.calls_used)} label="arena calls used" detail={cap ? `/ ${num(cap)} cap` : undefined} />
        <Stat value={elapsed} label="elapsed" />
        <Stat tone={run.status === 'completed' ? 'good' : ['failed', 'killed'].includes(run.status) ? 'bad' : undefined} value={STATUS_LABEL[run.status]} label="status" />
      </StatRow>

      {dec && (
        <div className="mb-[18px]">
          <Card armed={false} className="border-accent/40" tag="Your decision is needed" tagTone="amber" label={dec.kind === 'baseline_low' ? 'baseline pass rate is low' : `patch ${dec.patch_version ?? ''}`}>
            <div className="flex flex-wrap items-center gap-4">
              <span className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-amber-tint text-amber"><Gavel size={20} /></span>
              <p className="min-w-[240px] flex-1 text-[14px] text-ink-soft">
                {dec.kind === 'baseline_low' ? 'The golden pass rate is below your threshold. The run is paused until you choose to continue or stop.' : 'The blue team proposed a prompt patch. The run is paused until you approve it, edit it or reject it.'}
              </p>
              <Link to="/decision" className="inline-flex items-center gap-2 rounded-btn bg-accent px-[18px] py-2.5 text-sm font-semibold text-white no-underline shadow-primary">Review and decide <ArrowRight size={16} /></Link>
            </div>
          </Card>
        </div>
      )}

      <div className="mb-[18px]"><RunControls run={run} refresh={r.refresh} /></div>

      <div className="rise mb-[18px] flex flex-col gap-[18px]">
        <Card tag="Workflow" tagTone="accent" label="click a step to learn more">
          <WorkflowChart stageStates={settleStageStates(r.stageStates)} activeStage={r.activeStage} round={r.round} attempt={r.attempt} runStatus={run.status} />
        </Card>
        <div className="grid grid-cols-2 items-start gap-[18px] max-[980px]:grid-cols-1">
          <PhaseTimeline run={run} events={r.events} now={now} />
          <div className="flex flex-col gap-[18px]">
            <BaselinePanel run={run} events={r.events} awaitingBaseline={dec?.kind === 'baseline_low'} />
            <ArenaStrip byPersona={r.byPersona} progress={r.arenaProgress} round={r.round} />
          </div>
        </div>
      </div>
      {r.lastError && run.status !== 'completed' && <p role="alert" className="mb-[18px] rounded-chip border border-line bg-flagged-tint px-3.5 py-2.5 text-[13px] text-flagged"><b>Last error:</b> {r.lastError}</p>}
      <EventLog events={r.events} />
    </Page>
  );
}
