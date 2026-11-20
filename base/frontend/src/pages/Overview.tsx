import { useNavigate } from 'react-router-dom';
import { CirclePlus, FlaskConical, History, Play } from 'lucide-react';
import { Button, Card, Chip, Page, PageHead } from '../components/ui';
import { settleStageStates } from '../features/live/timeline';
import { WorkflowChart } from '../components/WorkflowChart';
import { STATUS_LABEL, STATUS_TONE, tickerText } from '../components/shell/status';
import { useActiveRunId } from '../state/activeRun';
import { useRun } from '../api/runStore';
import { startReplay } from '../features/replay/store';
import { TERMINAL_RUN_STATUSES } from '../api/types';
import { LatestRecap } from '../features/overview/LatestRecap';
import { HowItWorks } from '../features/overview/HowItWorks';
import { Kpis } from '../features/overview/Kpis';
import { AgentsSummary } from '../features/overview/AgentsSummary';
import { NoRunsCard } from '../features/demo/NoRunsCard';
import { enterDemo, isDemo } from '../features/demo/store';
import { RecentRuns } from '../features/overview/RecentRuns';

export default function OverviewPage() {
  const nav = useNavigate();
  const { selected, runs, select, loading } = useActiveRunId();
  // The chart shows a run only if you picked one or one is live; a fresh visit gets the idle chart plus a recap of the latest run.
  const liveRun = runs.find((x) => !TERMINAL_RUN_STATUSES.includes(x.status));
  const runId = selected ?? liveRun?.id ?? null;
  const recapId = runId ?? (runs.find((x) => x.status === 'completed') ?? runs[0])?.id ?? null;
  const r = useRun(runId, { replay: true });
  // A dead run (stopped, failed, killed, interrupted) never drives the chart; it is only reachable through Replay.
  const DEAD = ['stopped', 'failed', 'killed', 'interrupted'];
  const run = r.run && !r.notFound && (r.replaying || !DEAD.includes(r.run.status)) ? r.run : null;
  const recapRun = runs.find((x) => x.id === recapId);
  const canReplay = !!recapRun && TERMINAL_RUN_STATUSES.includes(recapRun.status);
  const ticker = run ? tickerText(run, r.events) : 'Idle. Nothing is running. Start a run to watch the loop work, or click any step above to see what it does.';
  const chartCard = (
    <Card tag="Live workflow" tagTone="accent" label={run ? `run ${run.id.slice(0, 8)} · click a step to see what happens inside` : 'idle · click any step to see what happens inside'}>
      <WorkflowChart idle={!run} stageStates={run ? settleStageStates(r.stageStates) : undefined} activeStage={r.activeStage} round={r.round} attempt={r.attempt || (run?.rounds?.[run.rounds.length - 1]?.attempts.at(-1)?.attempt ?? null)} runStatus={run?.status} />
      <div role="status" className="mt-3 flex min-h-[42px] items-center gap-2.5 rounded-[10px] border border-line bg-surface-2 px-3.5 py-2.5 text-[13px]">
        {run && <Chip tone={STATUS_TONE[run.status]} dot live={run.status === 'running'}>{STATUS_LABEL[run.status]}</Chip>}
        <span className="min-w-0 flex-1 text-ink-soft">{ticker}</span>
      </div>
    </Card>
  );
  return (
    <Page>
      <PageHead hero kicker={<><Chip tone="good" dot>Agent-agnostic</Chip>Red team + blue team, one loop</>} title="Attack your AI agent before your customers do."
        actions={<div className="flex max-w-[440px] flex-wrap justify-end gap-2.5">
          {!isDemo() && <Button variant="primary" icon={<FlaskConical size={16} />} onClick={() => enterDemo()} title="Open a recorded real run, offline, no API keys needed">Watch the demo run</Button>}
          <Button variant={isDemo() ? 'primary' : undefined} icon={<CirclePlus size={16} />} onClick={() => nav('/new')}>Start a run</Button>
          <Button icon={<History size={16} />} disabled={!canReplay} title={canReplay ? 'Play the finished run back from its recorded events in about 90 seconds' : 'A finished run is needed'}
            onClick={() => { if (recapId) { select(recapId); startReplay(recapId); window.scrollTo({ top: 0 }); } }}>Replay the latest run</Button>
          <Button icon={<Play size={16} />} disabled={!recapId} onClick={() => { if (recapId) select(recapId); nav('/live'); }}>Watch the latest run</Button>
        </div>}>
        Point Agent Arena at any conversational agent. Adversarial red-team personas attack it, a judge scores every conversation, the blue team patches the prompt, and a statistical regression gate decides whether it can ship. It only stops to ask you when a prompt changes or a release needs sign-off.
      </PageHead>

      {!loading && !runs.length && !isDemo() && <div className="mb-[18px]"><NoRunsCard /></div>}
      <Kpis />

      <div className="rise flex flex-col gap-[18px]">
        {chartCard}
        <AgentsSummary />
        <div className="grid items-start gap-[18px] min-[1700px]:grid-cols-[6fr_6fr]">
          {recapId && <LatestRecap runId={recapId} onOpen={select} />}
          <RecentRuns activeId={runId} onSelect={select} />
        </div>
        <HowItWorks />
      </div>
    </Page>
  );
}
