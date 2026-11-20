import { useEffect, useState } from 'react';
import { Pencil, Star } from 'lucide-react';
import { usePatchRun } from '../../api/hooks';
import { Button, useToast } from '../../components/ui';
import { cn } from '../../lib/cn';

const NOTE_MAX = 2000;

/** Star toggle, saved at once through PATCH /runs/{id}. */
export function StarButton({ runId, starred, className }: { runId: string; starred: boolean; className?: string }) {
  const patch = usePatchRun();
  const { toast } = useToast();
  return (
    <button type="button" aria-pressed={starred} aria-label={starred ? 'Remove star from this run' : 'Star this run'} title={starred ? 'Starred: click to remove' : 'Star this run to find it later'}
      onClick={() => patch.mutate({ runId, starred: !starred }, { onError: (e) => toast(e instanceof Error ? e.message : 'Could not save the star', { tone: 'bad' }) })}
      className={cn('inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg border-0 bg-transparent transition hover:bg-surface-2 active:scale-[0.92]', starred ? 'text-amber' : 'text-ink-faint hover:text-ink', className)}>
      <Star size={16} aria-hidden fill={starred ? 'currentColor' : 'none'} />
    </button>
  );
}

/** One-line note under a run; click to edit. Ctrl/Cmd+Enter saves, Escape cancels. */
export function RunNote({ runId, note, className, startEditing, onDone }: { runId: string; note: string | null | undefined; className?: string; startEditing?: boolean; onDone?: () => void }) {
  const patch = usePatchRun();
  const { toast } = useToast();
  const [editing, setEditingRaw] = useState(!!startEditing);
  const setEditing = (v: boolean) => { setEditingRaw(v); if (!v) onDone?.(); };
  const [draft, setDraft] = useState(note ?? '');
  useEffect(() => { if (!editing) setDraft(note ?? ''); }, [note, editing]);
  const save = () => {
    const next = draft.trim();
    if (next === (note ?? '')) { setEditing(false); return; }
    patch.mutate({ runId, note: next || null }, {
      onSuccess: () => setEditing(false),
      onError: (e) => toast(e instanceof Error ? e.message : 'Could not save the note', { tone: 'bad' }),
    });
  };
  if (!editing) {
    return (
      <button type="button" onClick={() => setEditing(true)} aria-label={note ? `Edit note: ${note}` : 'Add a note to this run'}
        className={cn('group flex max-w-full cursor-pointer items-center gap-1.5 border-0 bg-transparent p-0 text-left text-[12.5px]', note ? 'text-ink-soft' : 'text-ink-faint', className)}>
        <Pencil size={12} aria-hidden className="shrink-0 opacity-60 group-hover:opacity-100" />
        <span className={cn('min-w-0 truncate group-hover:text-ink', !note && 'italic')}>{note || 'Add a note'}</span>
      </button>
    );
  }
  return (
    <div className={cn('flex w-full flex-col gap-2', className)}>
      <label htmlFor={`note-${runId}`} className="sr-only">Run note</label>
      <textarea id={`note-${runId}`} autoFocus rows={2} maxLength={NOTE_MAX} value={draft} onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Escape') { setDraft(note ?? ''); setEditing(false); } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); } }}
        placeholder="Why does this run matter? (Ctrl+Enter saves)"
        className="w-full resize-y rounded-[10px] border border-line bg-surface-2 px-3 py-2 text-[13px] leading-[1.5] transition focus:border-accent focus:bg-white focus:outline-none focus:shadow-[0_0_0_3px_var(--accent-tint)]" />
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant="primary" loading={patch.isPending} onClick={save}>Save note</Button>
        <Button size="sm" onClick={() => { setDraft(note ?? ''); setEditing(false); }}>Cancel</Button>
        <span className="ml-auto font-mono text-[11px] text-ink-faint">{draft.length}/{NOTE_MAX}</span>
      </div>
    </div>
  );
}
