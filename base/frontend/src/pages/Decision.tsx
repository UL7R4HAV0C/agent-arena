import { Link } from 'react-router-dom';
import { GitCompare } from 'lucide-react';
import { useRun } from '../api/runStore';
import { Button, Card, Chip, Empty, ErrorState, Loading, Page, PageHead } from '../components/ui';
import { useActiveRunId } from '../state/activeRun';
import { BaselineDecision } from '../features/decision/BaselineDecision';
import { decisionHistory } from '../features/decision/helpers';
import { DecisionHistory } from '../features/decision/History';
import { PatchDecision } from '../features/decision/PatchDecision';

export default function DecisionPage() {
  const { runId, loading } = useActiveRunId();
  const r = useRun(runId);
  const d = r.pendingDecision;
  const history = decisionHistory(r.events);
  const kicker = d ? <Chip tone="amber" dot live>Decision needed</Chip> : <Chip tone="neutral">Patch</Chip>;

  let body;
  if (loading || (runId && r.loading && !r.run)) body = <Card><Loading label="Loading the run" /></Card>;
  else if (!runId) body = <Card><Empty icon={<GitCompare size={20} />} title="No run yet" action={<Link to="/new"><Button variant="primary">Start a new run</Button></Link>}>When the patcher changes the agent prompt (or the baseline looks weak), the decision appears here and in a banner on every screen. The run waits for you.</Empty></Card>;
  else if (r.error && !r.run) body = <Card><ErrorState error={r.error} onRetry={r.refresh} /></Card>;
  else if (d && r.run) body = d.kind === 'baseline_low' ? <BaselineDecision run={r.run} d={d} events={r.events} onDone={r.refresh} /> : <PatchDecision runId={r.run.id} d={d} onDone={r.refresh} />;
  else body = (
    <Card>
      <Empty icon={<GitCompare size={20} />} title="No decision is waiting" action={<Link to="/live"><Button>Open the live run</Button></Link>}>
        {r.run?.status === 'running' ? 'The run is working. When the patcher proposes a prompt change, it will stop here for you.' : r.isTerminal ? `This run is ${r.run?.status}. ${history.length ? 'Its decisions are listed below.' : 'It made no decisions that needed you.'}` : 'Nothing needs your attention right now.'}
      </Empty>
    </Card>
  );

  return (
    <Page>
      <PageHead kicker={kicker} title="Patch and decision">The patcher proposed a prompt change. Check what changed and why, then approve it, edit it or reject it.</PageHead>
      <div className="rise space-y-[18px]">
        {body}
        {history.length > 0 && <DecisionHistory rows={history} />}
      </div>
    </Page>
  );
}
