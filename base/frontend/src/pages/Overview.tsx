import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { CirclePlus, History, Play } from 'lucide-react';
import { usePresenter } from '../features/presenter/store';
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
import { RecentRuns } from '../features/overview/RecentRuns';

export default function OverviewPage() {
  const nav = useNavigate();
  const presenter = usePresenter();
  const { selected, runs, select } = useActiveRunId();
  // The chart shows a run only if you picked one or one is live; a fresh visit gets the idle chart plus a recap of the latest run.
  const liveRun = runs.find((x) => !TERMINAL_RUN_STATUSES.includes(x.status));
  const runId = selected ?? liveRun?.id ?? null;
  const recapId = runId ?? (runs.find((x) => x.status === 'completed') ?? runs[0])?.id ?? null;
  const r = useRun(runId, { replay: true });
  const run = r.run && !r.notFound ? r.run : null;
  const recapRun = runs.find((x) => x.id === recapId);
  const canReplay = !!recapRun && TERMINAL_RUN_STATUSES.includes(recapRun.status);
  const ticker = run ? tickerText(run, r.events) : 'Idle. Nothing is running. Start a run to watch the loop work, or click any step above to see what it does.';
  const chartCard = (
    <Card tag="Live workflow" tagTone="accent" label={run ? `run ${run.id.slice(0, 8)} · click a step to see what happens inside` : 'click any step to see what happens inside'} className={presenter ? 'pm-chart' : undefined}>
      <WorkflowChart idle={!run} stageStates={run ? settleStageStates(r.stageStates) : undefined} activeStage={r.activeStage} round={r.round} attempt={r.attempt || (run?.rounds?.[run.rounds.length - 1]?.attempts.at(-1)?.attempt ?? null)} runStatus={run?.status} />
      <div role="status" className="mt-3 flex min-h-[42px] items-center gap-2.5 rounded-[10px] border border-line bg-surface-2 px-3.5 py-2.5 text-[13px]">
        {run && <Chip tone={STATUS_TONE[run.status]} dot live={run.status === 'running'}>{STATUS_LABEL[run.status]}</Chip>}
        <span className="min-w-0 flex-1 text-ink-soft">{ticker}</span>
      </div>
    </Card>
  );
  if (presenter) {
    return (
      <Page>
        <PwideMarker />
        <h1 className="mb-4 font-display text-[28px] font-bold tracking-tight">Agent Arena{run ? <span className="ml-3 text-[18px] font-semibold text-ink-soft">{run.current_version}</span> : null}</h1>
        {chartCard}
      </Page>
    );
  }
  return (
    <Page>
      <PageHead hero kicker={<><Chip tone="good" dot>Agent-agnostic</Chip>red-team and eval loop</>} title="Attack your AI agent before your customers do."
        actions={<>
          <Button variant="primary" icon={<CirclePlus size={16} />} onClick={() => nav('/new')}>Start a run</Button>
          <Button icon={<History size={16} />} disabled={!canReplay} title={canReplay ? 'Play the finished run back from its recorded events in about 90 seconds' : 'A finished run is needed'}
            onClick={() => { if (recapId) { select(recapId); startReplay(recapId); window.scrollTo({ top: 0 }); } }}>Replay the latest run</Button>
          <Button icon={<Play size={16} />} disabled={!recapId} onClick={() => { if (recapId) select(recapId); nav('/live'); }}>Watch the latest run</Button>
        </>}>
        Point Agent Arena at any conversational agent. Adversarial personas attack it, a judge scores every conversation, a blue team patches the prompt, and a statistical gate decides whether it can ship. It only stops to ask you when a prompt changes or a release needs sign-off.
      </PageHead>

      <Kpis />

      <div className="rise flex flex-col gap-[18px]">
        {chartCard}
        {recapId && <LatestRecap runId={recapId} onOpen={select} />}
        <RecentRuns activeId={runId} onSelect={select} />
        <HowItWorks />
      </div>
    </Page>
  );
}

/** Lets the presenter layout use the full width: flags <main> while the presenter Overview is mounted. */
function PwideMarker() {
  useEffect(() => {
    const m = document.getElementById('main-content');
    m?.classList.add('pm-wide');
    return () => m?.classList.remove('pm-wide');
  }, []);
  return null;
}
