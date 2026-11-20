/** "Role prompts": attacker, simulator, judge, coach, patcher and persona prompts, with MLflow sync status and a sync button. */
import { useMemo, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Database, RefreshCw } from 'lucide-react';
import { Button, Card, Chip, Empty, ErrorState, Loading, useToast } from '../../components/ui';
import { post } from '../../api/client';
import { usePromptSyncStatus, usePrompts } from '../../api/hooks';
import { cn } from '../../lib/cn';
import { num, timeAgo } from '../../lib/format';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';
import { isDemo } from '../demo/store';
import { PromptViewer } from '../roles/PromptViewer';
import type { PromptSyncResult } from '../../api/types';

/** arena.judge.system -> judge; arena.persona.P01 -> persona; arena.attacker -> attacker */
const roleOf = (name: string) => name.replace(/^arena\./, '').split('.')[0].replace(/-.*$/, '');
const ORDER = ['attacker', 'simulator', 'judge', 'coach', 'patcher', 'persona'];

function SyncStrip() {
  const s = usePromptSyncStatus();
  const qc = useQueryClient();
  const { toast } = useToast();
  const sync = useMutation({
    mutationFn: () => post<PromptSyncResult>('/prompts/sync'),
    onSuccess: (r) => { toast(`MLflow sync: ${r.registered.length} registered, ${r.unchanged.length} unchanged${r.errors.length ? `, ${r.errors.length} errors` : ''}`, { tone: r.errors.length ? 'bad' : 'info' }); void qc.invalidateQueries({ queryKey: ['prompts'] }); },
    onError: (e: unknown) => toast(e instanceof Error ? e.message : 'Sync failed', { tone: 'bad' }),
  });
  const d = s.data;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2.5 border-b border-line px-[18px] py-3.5 text-[13px]">
      {s.isLoading ? <span className="text-ink-faint">Checking MLflow</span> : !d ? <Chip tone="neutral">{isDemo() ? 'sync status is not part of the demo recording' : 'sync status unavailable'}</Chip> : (
        <>
          <Chip tone={!d.mlflow_reachable ? 'flagged' : d.in_sync ? 'good' : 'amber'} dot>{!d.mlflow_reachable ? 'MLflow unreachable' : d.in_sync ? 'in sync' : 'files changed since last sync'}</Chip>
          <span className="text-ink-soft">{d.registered_prompts != null ? `${num(d.registered_prompts)} in MLflow` : 'registry count unknown'} · {num(d.local_prompts)} prompt files</span>
          <span className="text-ink-soft">last sync {d.last_sync_at ? timeAgo(d.last_sync_at) : 'never'}{d.last_sync ? ` (${d.last_sync.registered} registered, ${d.last_sync.unchanged} unchanged${d.last_sync.errors ? `, ${d.last_sync.errors} errors` : ''})` : ''}</span>
          {(d.last_error || d.mlflow_error) && <span className="min-w-0 max-w-full break-words text-flagged">{d.last_error ?? d.mlflow_error}</span>}
        </>
      )}
      {!isDemo() && <Button className="ml-auto" size="sm" variant="primary" icon={<RefreshCw size={13} />} loading={sync.isPending} onClick={() => sync.mutate()}>Sync to MLflow</Button>}
    </div>
  );
}

export function RolePrompts() {
  const q = usePrompts();
  const [picked, setPicked] = useState<string | null>(null);
  const rows = useMemo(() => (q.data ?? []).filter((r) => r.kind !== 'agent' && !r.name.startsWith('arena.agent.')).sort((a, b) => {
    const ra = ORDER.indexOf(roleOf(a.name)), rb = ORDER.indexOf(roleOf(b.name));
    return (ra < 0 ? 99 : ra) - (rb < 0 ? 99 : rb) || a.name.localeCompare(b.name);
  }), [q.data]);
  const sel = picked ?? rows[0]?.name ?? null;
  return (
    <Card tag="Role prompts" tagTone="accent" label={q.data ? `${rows.length} prompts · attacker, simulator, judge, coach, patcher, personas` : undefined} flush>
      <SyncStrip />
      {q.isLoading ? <Loading label="Reading the prompts" /> : q.error ? <ErrorState title="Could not read the prompt list" error={q.error} onRetry={() => void q.refetch()} /> : !rows.length ? (
        <Empty icon={<Database size={20} />} title="No role prompts registered yet">Run a sync to register the attacker, judge, coach, patcher and simulator prompts in MLflow.</Empty>
      ) : (
        <>
          <div className="max-h-[320px] overflow-auto">
            <table className={TABLE}>
              <thead><tr><th className={TH}>Role</th><th className={TH}>Name</th><th className={cn(TH, NUM)}>Version</th><th className={TH}>SHA</th><th className={TH}>MLflow</th></tr></thead>
              <tbody>{rows.map((r) => (
                <tr key={r.name} onClick={() => setPicked(r.name)} className={cn('cursor-pointer transition-colors hover:bg-surface-2', r.name === sel && 'bg-surface-2')}>
                  <td className={TD}><Chip tone="accent">{roleOf(r.name)}</Chip></td>
                  <td className={TD}><button type="button" onClick={(e) => { e.stopPropagation(); setPicked(r.name); }} className={cn('cursor-pointer border-none bg-transparent p-0 text-left font-mono text-[12.5px] text-ink', r.name === sel && 'font-semibold text-accent-ink')}>{r.name.replace(/^arena\./, '')}</button></td>
                  <td className={cn(TD, NUM)}>v{r.version}</td>
                  <td className={cn(TD, 'font-mono text-[12px] text-ink-faint')} title={r.sha256}>{r.sha256.slice(0, 8)}</td>
                  <td className={TD}><Chip tone="good" icon={<Database size={11} />}>registered</Chip></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          {sel && <div className="border-t border-line p-[18px]"><PromptViewer name={sel} /></div>}
        </>
      )}
    </Card>
  );
}
