import { useMemo, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Database, ExternalLink, RefreshCw, Search } from 'lucide-react';
import { Button, Card, Chip, Empty, ErrorState, Loading, Segmented, Switch, useToast } from '../../components/ui';
import { post } from '../../api/client';
import { usePrompts } from '../../api/hooks';
import { cn } from '../../lib/cn';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';
import { Confirm } from '../settings/Confirm';
import { agentIdFromPrompt, personaIdFromPrompt } from './util';
import type { PromptRegistryEntry } from '../../api/types';

export const MLFLOW_URL = 'http://127.0.0.1:5000';
interface SyncReport { registered: Array<{ name: string; version: number | null }>; unchanged: string[]; [k: string]: unknown }

const KIND_TONE = { agent: 'accent', persona: 'good' } as const;
const PAGE = 20;

export function Registry({ onPickAgent, onPickPersona, picked }: { onPickAgent: (id: string) => void; onPickPersona: (id: string) => void; picked: string | null }) {
  const q = usePrompts();
  const qc = useQueryClient();
  const { toast } = useToast();
  const [kind, setKind] = useState('all');
  const [search, setSearch] = useState('');
  const [limit, setLimit] = useState(PAGE);
  const [dry, setDry] = useState(true);
  const [confirm, setConfirm] = useState(false);
  const [report, setReport] = useState<{ dry: boolean; data: SyncReport } | null>(null);
  const sync = useMutation({
    mutationFn: (dryRun: boolean) => post<SyncReport>(`/prompts/sync?dry_run=${dryRun}`).then((data) => ({ dry: dryRun, data })),
    onSuccess: (r) => { setReport(r); setConfirm(false); if (!r.dry) void qc.invalidateQueries({ queryKey: ['prompts'] }); },
    onError: (e: unknown) => { setConfirm(false); toast(e instanceof Error ? e.message : 'Sync failed', { tone: 'bad' }); },
  });

  const rows = useMemo(() => q.data ?? [], [q.data]);
  const kinds = useMemo(() => { const c = new Map<string, number>(); rows.forEach((r) => c.set(r.kind, (c.get(r.kind) ?? 0) + 1)); return [...c.entries()].sort((a, b) => b[1] - a[1]); }, [rows]);
  const filtered = useMemo(() => {
    const s = search.trim().toLowerCase();
    return rows.filter((r) => (kind === 'all' || r.kind === kind) && (!s || r.name.toLowerCase().includes(s) || r.source_path.toLowerCase().includes(s) || r.sha256.startsWith(s)));
  }, [rows, kind, search]);
  const shown = filtered.slice(0, limit);
  const pick = (r: PromptRegistryEntry) => {
    const a = agentIdFromPrompt(r.name), p = personaIdFromPrompt(r.name);
    if (a) onPickAgent(a); else if (p) onPickPersona(p);
  };
  const clickable = (r: PromptRegistryEntry) => !!(agentIdFromPrompt(r.name) || personaIdFromPrompt(r.name));

  return (
    <Card tag={<span className="inline-flex items-center gap-1.5"><Database size={12} />MLflow prompt registry</span>} tagTone="accent" label={q.data ? `${filtered.length} of ${rows.length} prompts` : undefined} className="rise-item"
      actions={<a href={MLFLOW_URL} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 py-1.5 text-[12.5px] font-semibold text-accent-ink no-underline hover:underline">Open MLflow<ExternalLink size={12} aria-hidden /><span className="sr-only">(opens in a new tab)</span></a>} flush>
      <div className="flex flex-wrap items-center gap-3 border-b border-line px-[18px] py-3.5">
        <label className="relative min-w-[200px] flex-1">
          <span className="sr-only">Search prompts</span>
          <Search size={14} aria-hidden className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-ink-faint" />
          <input value={search} onChange={(e) => { setSearch(e.target.value); setLimit(PAGE); }} placeholder="Search name, path or sha" className="w-full rounded-btn border border-line bg-surface py-2 pl-9 pr-3 font-mono text-[12.5px] transition focus:border-accent" />
        </label>
        <div className="flex items-center gap-3">
          <label className="flex cursor-pointer items-center gap-2 text-[12.5px] text-ink-soft"><Switch on={dry} onChange={setDry} label="Dry run" />Dry run</label>
          <Button size="sm" variant="primary" icon={<RefreshCw size={13} />} loading={sync.isPending && !confirm} onClick={() => (dry ? sync.mutate(true) : setConfirm(true))}>Sync to MLflow</Button>
        </div>
      </div>
      {kinds.length > 0 && (
        <div className="overflow-x-auto border-b border-line px-[18px] py-3">
          <Segmented label="Filter by kind" value={kind} onChange={(k) => { setKind(k); setLimit(PAGE); }} items={[{ key: 'all', label: `all ${rows.length}` }, ...kinds.map(([k, n]) => ({ key: k, label: `${k} ${n}` }))]} />
        </div>
      )}
      {report && (
        <div className="banner-in border-b border-line bg-[color-mix(in_srgb,var(--accent)_6%,var(--surface))] px-[18px] py-3.5 text-[13px]" role="status">
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <Chip tone={report.dry ? 'neutral' : 'good'}>{report.dry ? 'dry run: nothing written' : 'synced'}</Chip>
            <b>{report.data.registered.length}</b> {report.dry ? 'would be registered' : 'registered'}, <b>{report.data.unchanged.length}</b> unchanged
            <button type="button" className="ml-auto cursor-pointer border-none bg-transparent text-[12px] font-semibold text-ink-faint hover:text-ink" onClick={() => setReport(null)}>Dismiss</button>
          </div>
          {report.data.registered.length > 0
            ? <ul className="m-0 flex list-none flex-wrap gap-2 p-0">{report.data.registered.map((r) => <li key={r.name}><Chip tone="amber">{r.name}{r.version != null ? ` v${r.version}` : ' (new)'}</Chip></li>)}</ul>
            : <p className="text-ink-soft">Registry is in sync with the files on disk.</p>}
        </div>
      )}
      {q.isLoading ? <Loading label="Reading the registry" /> : q.error ? <ErrorState title="MLflow prompt registry unreachable" error={q.error} onRetry={() => void q.refetch()} /> : !rows.length ? (
        <Empty icon={<Database size={20} />} title="Registry is empty" action={<Button size="sm" variant="primary" onClick={() => sync.mutate(true)}>Preview a sync</Button>}>Nothing is registered yet. A sync registers every prompt file under version control.</Empty>
      ) : !filtered.length ? (
        <Empty icon={<Search size={20} />} title="No prompt matches">Try another kind or clear the search.</Empty>
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className={TABLE}>
              <thead><tr><th className={TH}>Name</th><th className={cn(TH, NUM)}>Version</th><th className={TH}>Kind</th><th className={TH}>SHA</th><th className={cn(TH, 'max-[1100px]:hidden')}>Source path</th><th className={TH}>Storage</th></tr></thead>
              <tbody>
                {shown.map((r) => {
                  const id = agentIdFromPrompt(r.name) ?? personaIdFromPrompt(r.name), on = !!id && id === picked && clickable(r);
                  return (
                    <tr key={r.name} className={cn('transition-colors', clickable(r) && 'cursor-pointer hover:bg-surface-2', on && 'bg-surface-2')} onClick={() => pick(r)}>
                      <td className={TD}>
                        {clickable(r)
                          ? <button type="button" onClick={(e) => { e.stopPropagation(); pick(r); }} className={cn('cursor-pointer border-none bg-transparent p-0 text-left font-mono text-[12.5px] text-ink', on && 'font-semibold text-accent-ink')}>{r.name}</button>
                          : <span className="font-mono text-[12.5px]">{r.name}</span>}
                      </td>
                      <td className={cn(TD, NUM)}>v{r.version}</td>
                      <td className={TD}><Chip tone={KIND_TONE[r.kind as keyof typeof KIND_TONE] ?? 'neutral'}>{r.kind}</Chip></td>
                      <td className={cn(TD, 'font-mono text-[12px] text-ink-faint')} title={r.sha256}>{r.sha256.slice(0, 8)}</td>
                      <td className={cn(TD, 'max-w-[280px] truncate font-mono text-[11.5px] text-ink-faint max-[1100px]:hidden')} title={r.source_path}>{r.source_path}</td>
                      <td className={TD}><Chip tone="good" icon={<Database size={11} />}>stored in MLflow</Chip></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {filtered.length > shown.length && (
            <div className="flex items-center justify-between gap-3 border-t border-line px-[18px] py-3 text-[12.5px] text-ink-soft">
              <span>Showing {shown.length} of {filtered.length}</span>
              <span className="flex gap-2"><Button size="sm" onClick={() => setLimit((l) => l + PAGE)}>Show {Math.min(PAGE, filtered.length - shown.length)} more</Button><Button size="sm" onClick={() => setLimit(filtered.length)}>Show all</Button></span>
            </div>
          )}
        </>
      )}
      <Confirm open={confirm} onClose={() => setConfirm(false)} onConfirm={() => sync.mutate(false)} loading={sync.isPending} title="Sync prompts to MLflow" confirmLabel="Sync now">
        <p>This registers every prompt file whose content changed as a new version in the MLflow prompt registry. Unchanged prompts are left alone. It makes no LLM calls.</p>
        <p>Tip: leave Dry run on first to preview exactly which prompts would be registered.</p>
      </Confirm>
    </Card>
  );
}
