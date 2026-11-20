/**
 * Two-step block pickers built on useVersionFamilies: AgentCards (one card per agent family = a root version and its descendants)
 * and VersionCards (that agent's own versions only, newest first, latest and promoted marked, collapsible prompt preview).
 */
import { useState } from 'react';
import { Check, ChevronDown, ChevronRight } from 'lucide-react';
import { useAgent } from '../api/hooks';
import { Chip } from './ui';
import { useVersionFamilies } from './VersionPicker';
import { cn } from '../lib/cn';
import { num, pct, timeAgo } from '../lib/format';

type Fams = ReturnType<typeof useVersionFamilies>['families'];
const statusTone = (s: string) => (s === 'promoted' ? 'good' : s === 'rejected' ? 'flagged' : s === 'baseline' ? 'accent' : 'neutral');
const ORIGIN_LABEL: Record<string, string> = { baseline: 'database', manual: 'pasted', patcher: 'patched' };

export function AgentCards({ families, value, onPick, compact, label = 'Agents' }: { families: Fams; value: string | null; onPick: (root: string) => void; compact?: boolean; label?: string }) {
  return (
    <div role="group" aria-label={label} className={cn('grid gap-3', compact ? 'grid-cols-[repeat(auto-fill,minmax(190px,1fr))]' : 'grid-cols-[repeat(auto-fill,minmax(240px,1fr))]')}>
      {families.map((f) => {
        const sel = f.root === value, rows = [...f.rows].sort((a, b) => (b.a.created_at ?? '').localeCompare(a.a.created_at ?? ''));
        const rated = rows.find((r) => r.passRate != null), root = f.rows.find((r) => r.a.id === f.root) ?? f.rows[0];
        return (
          <button key={f.root} type="button" aria-pressed={sel} onClick={() => onPick(f.root)}
            className={cn('block min-w-0 cursor-pointer overflow-hidden rounded-[14px] border bg-surface p-0 text-left font-[inherit] text-inherit transition duration-[180ms] ease-ease hover:-translate-y-0.5 hover:shadow-[0_14px_24px_-18px_var(--shadow-2)]', sel ? 'border-accent shadow-[0_0_0_3px_var(--accent-tint)]' : 'border-line')}>
            <div className="flex items-center justify-between gap-2 border-b border-line bg-surface-2 px-3.5 py-2">
              <Chip tone="accent">{ORIL(root?.a.origin)}</Chip>
              <span className="flex items-center gap-1.5 font-mono text-[11px] text-ink-faint">{f.rows.length} {f.rows.length === 1 ? 'version' : 'versions'}{sel && <Check size={13} className="text-accent-ink" aria-label="selected" />}</span>
            </div>
            <div className={cn('px-3.5', compact ? 'py-2.5' : 'pb-3.5 pt-3')}>
              <div className="break-all font-mono text-[14px] font-bold">{f.root}</div>
              <div className="mt-1 text-[12px] text-ink-soft">latest <span className="font-mono">{rows[0]?.a.id}</span>{rows[0]?.a.created_at && <span className="text-ink-faint"> · {timeAgo(rows[0].a.created_at)}</span>}</div>
              {!compact && <div className="mt-2 flex flex-wrap gap-1.5"><Chip>{rated ? `pass ${pct(rated.passRate)}` : 'not measured'}</Chip><Chip>{num(rows[0]?.a.words)} words</Chip></div>}
            </div>
          </button>
        );
      })}
    </div>
  );
}
const ORIL = (o?: string) => ORIGIN_LABEL[o ?? ''] ?? o ?? 'agent';

function Prompt({ id }: { id: string }) {
  const q = useAgent(id);
  if (q.isLoading) return <p className="m-0 text-[12px] text-ink-faint">Loading prompt...</p>;
  if (!q.data) return <p className="m-0 text-[12px] text-flagged">Could not load this prompt.</p>;
  return <pre tabIndex={0} aria-label={`System prompt of ${id}`} className="m-0 max-h-[180px] overflow-y-auto whitespace-pre-wrap rounded-lg border border-line bg-surface-2 px-3 py-2.5 font-mono text-[11.5px] leading-[1.5]">{q.data.system_prompt}</pre>;
}

export function VersionCards({ family, value, onPick }: { family: Fams[number] | undefined; value: string | null; onPick: (id: string) => void }) {
  const [open, setOpen] = useState<string | null>(null);
  if (!family) return null;
  const rows = [...family.rows].sort((a, b) => (b.a.created_at ?? '').localeCompare(a.a.created_at ?? ''));
  return (
    <div role="group" aria-label={`Versions of ${family.root}`} className="grid max-h-[460px] grid-cols-[repeat(auto-fill,minmax(250px,1fr))] gap-3 overflow-y-auto p-1">
      {rows.map((r, i) => {
        const sel = r.a.id === value, isOpen = open === r.a.id;
        return (
          <div key={r.a.id} className={cn('flex min-w-0 flex-col overflow-hidden rounded-[14px] border bg-surface', sel ? 'border-accent shadow-[0_0_0_3px_var(--accent-tint)]' : 'border-line')}>
            <button type="button" aria-pressed={sel} onClick={() => onPick(r.a.id)} className="block w-full cursor-pointer border-0 bg-transparent p-0 text-left font-[inherit] text-inherit">
              <div className="flex flex-wrap items-center justify-between gap-1.5 border-b border-line bg-surface-2 px-3.5 py-2">
                <span className="flex flex-wrap items-center gap-1.5"><Chip tone={statusTone(r.a.status)}>{r.a.status}</Chip>{i === 0 && <Chip tone="accent">latest</Chip>}</span>
                <span className="flex items-center gap-1.5 font-mono text-[11px] text-ink-faint">{r.a.origin}{sel && <Check size={13} className="text-accent-ink" aria-label="selected" />}</span>
              </div>
              <div className="px-3.5 pb-3 pt-3">
                <div className="break-all font-mono text-[14px] font-bold" style={{ paddingLeft: r.depth * 0 }}>{r.a.id}</div>
                <div className="mt-1 text-[12px] text-ink-soft">{r.a.parent_id ? <>patched from <span className="font-mono">{r.a.parent_id}</span></> : 'root version, no parent'}{r.a.created_at && <span className="text-ink-faint"> · {timeAgo(r.a.created_at)}</span>}</div>
                <div className="mt-2 flex flex-wrap gap-1.5"><Chip tone="accent">{num(r.a.words)} words</Chip><Chip>{r.passRate != null ? `pass ${pct(r.passRate)}` : 'pass rate not measured'}</Chip></div>
              </div>
            </button>
            <div className="mt-auto border-t border-line px-3.5 py-2">
              <button type="button" aria-expanded={isOpen} aria-label={`${isOpen ? 'Hide' : 'View'} prompt of ${r.a.id}`} onClick={() => setOpen(isOpen ? null : r.a.id)} className="inline-flex cursor-pointer items-center gap-1 border-0 bg-transparent p-0 text-[12px] font-semibold text-accent-ink">
                {isOpen ? <ChevronDown size={13} aria-hidden /> : <ChevronRight size={13} aria-hidden />}view prompt
              </button>
              {isOpen && <div className="mt-2"><Prompt id={r.a.id} /></div>}
            </div>
          </div>
        );
      })}
    </div>
  );
}
