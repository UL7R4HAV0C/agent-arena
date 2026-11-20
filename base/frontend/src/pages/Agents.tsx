import { Bot } from 'lucide-react';
import { Card, Chip, Empty, ErrorState, Loading, Page, PageHead, Stat, StatRow } from '../components/ui';
import { AgentCard } from '../features/agents/AgentCard';
import { useAgentFamilies } from '../features/agents/useAgentFamilies';

export default function AgentsPage() {
  const { families, totalAgents, totalVersions, loading, error, refetch } = useAgentFamilies();
  const originNames = [...new Set(families.map((f) => f.origin))];
  const origins = originNames.length;
  return (
    <Page>
      <PageHead kicker={<><Chip tone="good" dot>Agent-agnostic</Chip><span>every agent under test</span></>} title="Agents">
        Agent Arena does not care what is behind the agent. Bring a prompt from the database, paste one, or connect a URL: the same personas, judge and gate run against all of them.
      </PageHead>
      <div className="rise space-y-[18px]">
        <StatRow>
          <Stat tone="accent" value={loading ? '-' : String(totalAgents)} label="agents" />
          <Stat value={loading ? '-' : String(totalVersions)} label="versions" detail="including every patch" />
          <Stat value={loading ? '-' : String(origins)} label={origins === 1 ? 'origin' : 'origins'} detail={originNames.join(", ")} />
        </StatRow>
        {loading ? <Loading label="Loading agents" />
          : error ? <ErrorState error={error} onRetry={refetch} title="Could not load agents" />
          : !families.length ? <Empty icon={<Bot size={20} />} title="No agents yet">Register an agent from New run: paste a prompt or connect a URL.</Empty>
          : (
            <Card tag="Agents" label={`${totalAgents} · read live from the registry`}>
              <div className="grid grid-cols-2 gap-3.5 max-[900px]:grid-cols-1 min-[1700px]:grid-cols-3">{families.map((f) => <AgentCard key={f.id} f={f} />)}</div>
            </Card>
          )}
      </div>
    </Page>
  );
}
