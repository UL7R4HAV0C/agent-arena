import { Page, PageHead, BeingBuilt, Card } from '../components/ui';
import { WorkflowChart } from '../components/WorkflowChart';
import { useActiveRunId } from '../state/activeRun';
import { useRun } from '../api/runStore';

export default function OverviewPage() {
  const { runId } = useActiveRunId();
  const r = useRun(runId);
  return (
    <Page>
      <PageHead hero kicker="Red-team and eval loop" title="Attack your AI agent before your customers do.">
        Nine steps run in a loop: test the basics, attack, judge, verify, patch, regress, gate, release.
      </PageHead>
      <div className="rise">
        <Card tag="How it works" label={r.run ? `run ${r.run.id.slice(0, 8)}` : 'idle: click a step to see what it does'}>
          <WorkflowChart idle={!r.run} stageStates={r.run ? r.stageStates : undefined} activeStage={r.activeStage} round={r.round} attempt={r.attempt} runStatus={r.run?.status} />
        </Card>
        <div className="mt-[18px]"><BeingBuilt name="Overview" /></div>
      </div>
    </Page>
  );
}
