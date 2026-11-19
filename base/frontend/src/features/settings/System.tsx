import type { ReactNode } from 'react';
import { Card, Chip, Loading } from '../../components/ui';
import { useAgents, useHealth, useMetricsSummary, usePrompts } from '../../api/hooks';
import { cn } from '../../lib/cn';
import { num } from '../../lib/format';

type St = 'ok' | 'bad' | 'wait';
function Row({ name, state, detail }: { name: string; state: St; detail: ReactNode }) {
  return (
    <li className="flex items-center gap-3 border-t border-line px-[22px] py-3 text-[13.5px] first:border-t-0">
      <span aria-hidden className={cn('h-2 w-2 shrink-0 rounded-full', state === 'ok' ? 'bg-good' : state === 'bad' ? 'bg-flagged' : 'bg-ink-faint')} />
      <span className="font-semibold">{name}</span>
      <span className="sr-only">{state === 'ok' ? 'reachable' : state === 'bad' ? 'unreachable' : 'checking'}</span>
      <span className="ml-auto min-w-0 truncate text-right text-[12.5px] text-ink-soft">{detail}</span>
    </li>
  );
}
const st = (q: { isLoading: boolean; error: unknown }): St => (q.isLoading ? 'wait' : q.error ? 'bad' : 'ok');
const msg = (e: unknown) => (e instanceof Error ? e.message : 'unreachable');

export function System() {
  const health = useHealth(), agents = useAgents(), prompts = usePrompts(), m = useMetricsSummary();
  return (
    <Card tag="System" label="live checks" flush className="rise-item">
      <ul className="m-0 list-none p-0">
        <Row name="Arena API" state={st(health)} detail={health.data ? <>healthz {health.data.status}, llm_mode {health.data.llm_mode}</> : health.error ? msg(health.error) : 'checking'} />
        <Row name="Agents service" state={st(agents)} detail={agents.data ? `${agents.data.length} agent versions listed via /api/agents` : agents.error ? msg(agents.error) : 'checking'} />
        <Row name="MLflow prompt registry" state={st(prompts)} detail={prompts.data ? `${prompts.data.length} prompts readable` : prompts.error ? msg(prompts.error) : 'checking'} />
      </ul>
      <div className="border-t border-line px-[22px] py-4">
        <div className="mb-2.5 font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-faint">Database counts</div>
        {m.isLoading ? <Loading className="py-2" /> : m.error ? <p className="text-sm text-flagged">Metrics unavailable: {msg(m.error)}</p> : m.data && (
          <div className="flex flex-wrap gap-2">
            <Chip>{num(m.data.conversations_total)} conversations</Chip><Chip>{num(m.data.conversations_last_hour)} last hour</Chip>
            <Chip>{num(m.data.verified_test_cases)} verified test cases</Chip><Chip tone={m.data.open_severe_clusters ? 'amber' : 'neutral'}>{num(m.data.open_severe_clusters)} open severe clusters</Chip>
            <Chip>{num(m.data.llm_calls_last_hour)} LLM calls last hour</Chip><Chip>{num(m.data.targets)} targets</Chip><Chip>{num(m.data.versions)} versions</Chip>
          </div>
        )}
      </div>
    </Card>
  );
}
