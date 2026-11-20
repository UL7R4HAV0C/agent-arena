import { useState } from 'react';
import { Check, X } from 'lucide-react';
import { Card, Chip, ErrorState, Loading } from '../../components/ui';
import { useAgents, useReadiness, useRunSnapshot } from '../../api/hooks';
import { useActiveRunId } from '../../state/activeRun';
import { VersionSelect } from '../prompts/VersionSelect';
import { cn } from '../../lib/cn';
import { READINESS_LABEL, readinessDetail } from '../result/helpers';

export function Readiness() {
  const agents = useAgents();
  const { runId } = useActiveRunId();
  const run = useRunSnapshot(runId).data;
  const ids = (agents.data ?? []).map((a) => a.id);
  const [pick, setPick] = useState<string | null>(null);
  const version = pick ?? run?.current_version ?? ids[ids.length - 1] ?? null;
  const q = useReadiness(version);
  return (
    <Card tag={q.data ? (q.data.ready ? 'Ready to release' : 'Not ready') : 'Release readiness'} tagTone={q.data ? (q.data.ready ? 'good' : 'amber') : 'neutral'} label={run && version === run.current_version ? 'active run version' : undefined} flush className="h-full"
      actions={ids.length > 0 && version ? <VersionSelect ids={ids} value={version} onChange={setPick} label="Version to check" /> : undefined}>
      {!version ? <p className="px-[22px] py-8 text-center text-sm text-ink-soft">{agents.isLoading ? 'Loading versions.' : 'No agent version exists yet.'}</p> : q.isLoading ? <Loading /> : q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : q.data && (
        <ul className="m-0 list-none p-0">
          {q.data.checks.map((c, i) => (
            <li key={c.name} className={cn('flex items-start gap-3 px-[22px] py-3 text-[13.5px]', i > 0 && 'border-t border-line')}>
              <span aria-hidden className={cn('mt-0.5 inline-flex h-[22px] w-[22px] shrink-0 items-center justify-center rounded-full text-white', c.ok ? 'bg-good' : 'bg-flagged')}>{c.ok ? <Check size={12} strokeWidth={3} /> : <X size={12} strokeWidth={3} />}</span>
              <div className="min-w-0 break-words [overflow-wrap:anywhere]"><div className="font-semibold">{READINESS_LABEL[c.name] ?? c.name}<span className="sr-only">: {c.ok ? 'passed' : 'failed'}</span></div><div className="text-[12.5px] text-ink-soft" title={c.detail}>{readinessDetail(c.name, c.detail, c.ok, version)}</div></div>
            </li>
          ))}
          <li className="border-t border-line px-[22px] py-3"><Chip tone={q.data.ready ? 'good' : 'amber'}>{q.data.checks.filter((c) => c.ok).length} of {q.data.checks.length} checks met</Chip></li>
        </ul>
      )}
    </Card>
  );
}
