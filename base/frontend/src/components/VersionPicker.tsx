/**
 * VersionPicker: the one shared control for choosing an agent version, grouped by agent family (a root version and its descendants,
 * children indented). Each option shows id, parent, origin, created date, prompt word count, status and the latest pass rate when
 * a run measured one, plus a collapsible "view prompt" preview. Searchable and keyboard accessible (combobox + listbox:
 * type to filter, Up/Down/Home/End move, Enter selects, Escape closes).
 *
 *   <VersionPicker label="Version A" value={id} onChange={setId} />                  dropdown (popover, portal)
 *   <VersionPicker label="Agent" value={id} onChange={setId} variant="list" />       inline list, always open (wizard)
 * Props: ids (only offer these), includeNoPrompt (default false: rows without a prompt cannot be run).
 */
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useQueries } from '@tanstack/react-query';
import { ChevronDown, ChevronRight, Search } from 'lucide-react';
import { get } from '../api/client';
import { useAgent, useAgents } from '../api/hooks';
import type { AgentListItem, LineageNode } from '../api/types';
import { Chip } from './ui';
import { cn } from '../lib/cn';
import { num, pct } from '../lib/format';

interface Row { a: AgentListItem; depth: number; root: string; passRate: number | null }
interface Family { root: string; rows: Row[] }

const statusTone = (s: string) => (s === 'promoted' ? 'good' : s === 'rejected' ? 'flagged' : s === 'baseline' ? 'accent' : 'neutral');
const shortDate = (iso: string | null) => { if (!iso) return '-'; const d = new Date(iso); return Number.isNaN(d.getTime()) ? '-' : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: '2-digit' }); };

/** Families from GET /agents (+ pass rate from each family's lineage; unknown stays null). Shared by every picker instance through the query cache. */
export function useVersionFamilies(onlyIds?: string[], includeNoPrompt = false) {
  const agents = useAgents();
  const list = useMemo(() => (agents.data ?? []).filter((a) => (includeNoPrompt || a.has_prompt !== false) && (!onlyIds || onlyIds.includes(a.id))), [agents.data, onlyIds, includeNoPrompt]);
  const all = useMemo(() => agents.data ?? [], [agents.data]);
  const roots = useMemo(() => { const ids = new Set(all.map((a) => a.id)); return all.filter((a) => !a.parent_id || !ids.has(a.parent_id)).map((a) => a.id); }, [all]);
  const lin = useQueries({ queries: roots.map((r) => ({ queryKey: ['agents', 'lineage', r], staleTime: 10_000, queryFn: async () => (await get<{ nodes: LineageNode[] }>(`/agents/${encodeURIComponent(r)}/lineage`)).nodes })) });
  const rates = useMemo(() => { const m = new Map<string, number>(); lin.forEach((l) => (l.data ?? []).forEach((n) => { if (n.pass_rate != null) m.set(n.id, n.pass_rate); })); return m; }, [lin]);
  const families = useMemo<Family[]>(() => {
    const ids = new Set(list.map((a) => a.id)), full = new Map(all.map((a) => [a.id, a]));
    const kids = new Map<string, AgentListItem[]>();
    const rootOf = (a: AgentListItem): string => { let c = a, n = 0; while (c.parent_id && full.has(c.parent_id) && n++ < 50) c = full.get(c.parent_id)!; return c.id; };
    const top: AgentListItem[] = [];
    for (const a of list) {
      // a version whose parent is filtered out becomes a top-level entry of its family
      if (a.parent_id && ids.has(a.parent_id)) kids.set(a.parent_id, [...(kids.get(a.parent_id) ?? []), a]); else top.push(a);
    }
    const byDate = (x: AgentListItem, y: AgentListItem) => (x.created_at ?? '').localeCompare(y.created_at ?? '');
    const groups = new Map<string, Row[]>();
    const walk = (a: AgentListItem, depth: number, root: string) => {
      groups.set(root, [...(groups.get(root) ?? []), { a, depth, root, passRate: rates.get(a.id) ?? null }]);
      [...(kids.get(a.id) ?? [])].sort(byDate).forEach((c) => walk(c, depth + 1, root));
    };
    top.sort(byDate).forEach((a) => walk(a, 0, rootOf(a)));
    const fams = [...groups].map(([root, rows]) => ({ root, rows }));
    const newest = (f: Family) => f.rows.map((r) => r.a.created_at ?? '').sort().at(-1) ?? '';
    return fams.sort((x, y) => newest(y).localeCompare(newest(x)));
  }, [list, all, rates]);
  return { families, agents, rootOf: (id: string) => { const full = new Map(all.map((a) => [a.id, a])); let c = full.get(id), n = 0; while (c?.parent_id && full.has(c.parent_id) && n++ < 50) c = full.get(c.parent_id); return c?.id ?? id; } };
}

function Preview({ id }: { id: string }) {
  const q = useAgent(id);
  if (q.isLoading) return <p className="m-0 px-3 pb-2 text-[12px] text-ink-faint">Loading prompt...</p>;
  if (q.error || !q.data) return <p className="m-0 px-3 pb-2 text-[12px] text-flagged">Could not load this prompt.</p>;
  return <pre tabIndex={0} aria-label={`System prompt of ${id}`} className="m-0 mx-3 mb-2 max-h-[200px] overflow-y-auto whitespace-pre-wrap rounded-lg border border-line bg-surface-2 px-3 py-2.5 font-mono text-[11.5px] leading-[1.5] text-ink">{q.data.system_prompt}</pre>;
}

export interface VersionPickerProps {
  value: string | null | undefined;
  onChange: (id: string) => void;
  label: string;
  variant?: 'dropdown' | 'list';
  ids?: string[];
  /** only versions of this agent family (root version id) */
  family?: string;
  includeNoPrompt?: boolean;
  className?: string;
  /** max height of the option list in px (default 340; list variant 420) */
  maxHeight?: number;
}

function Options({ families, value, onPick, query, setQuery, uid, maxHeight, autoFocus, onEscape }: {
  families: Family[]; value: string | null | undefined; onPick: (id: string) => void; query: string; setQuery: (q: string) => void; uid: string; maxHeight: number; autoFocus?: boolean; onEscape?: () => void;
}) {
  const [preview, setPreview] = useState<string | null>(null);
  const q = query.trim().toLowerCase();
  const shown = useMemo(() => families.map((f) => ({ ...f, rows: f.rows.filter((r) => !q || [r.a.id, r.a.origin, r.a.status, r.a.parent_id ?? '', f.root].some((s) => s.toLowerCase().includes(q))) })).filter((f) => f.rows.length), [families, q]);
  const flat = useMemo(() => shown.flatMap((f) => f.rows), [shown]);
  const [active, setActive] = useState(0);
  useEffect(() => { const i = flat.findIndex((r) => r.a.id === value); setActive(i >= 0 ? i : 0); }, [q, flat.length]); // eslint-disable-line react-hooks/exhaustive-deps
  const listRef = useRef<HTMLDivElement>(null);
  useEffect(() => { listRef.current?.querySelector<HTMLElement>(`[data-idx="${active}"]`)?.scrollIntoView({ block: 'nearest' }); }, [active]);
  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive((i) => Math.min(flat.length - 1, i + 1)); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive((i) => Math.max(0, i - 1)); }
    else if (e.key === 'Home') { e.preventDefault(); setActive(0); }
    else if (e.key === 'End') { e.preventDefault(); setActive(flat.length - 1); }
    else if (e.key === 'Enter') { e.preventDefault(); if (flat[active]) onPick(flat[active].a.id); }
    else if (e.key === 'Escape' && onEscape) { e.preventDefault(); e.stopPropagation(); onEscape(); }
  };
  let idx = -1;
  return (
    <div>
      <div className="relative border-b border-line">
        <Search size={14} aria-hidden className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-ink-faint" />
        <input autoFocus={autoFocus} type="search" role="combobox" aria-expanded="true" aria-controls={`${uid}-lb`} aria-autocomplete="list" aria-activedescendant={flat[active] ? `${uid}-o${active}` : undefined}
          aria-label="Search versions" placeholder="Search by version, origin or status" value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={onKey}
          className="w-full border-0 bg-transparent py-2.5 pl-9 pr-3 text-[13px] text-ink placeholder:text-ink-faint focus:outline-none" />
      </div>
      <div ref={listRef} id={`${uid}-lb`} role="listbox" aria-label="Agent versions" style={{ maxHeight }} className="overflow-y-auto overscroll-contain py-1">
        {!flat.length && <p className="m-0 px-4 py-6 text-center text-[13px] text-ink-faint">No version matches &ldquo;{query}&rdquo;.</p>}
        {shown.map((f) => (
          <div key={f.root} role="group" aria-label={`Agent ${f.root}`}>
            <div className="sticky top-0 z-[1] flex items-center justify-between gap-2 border-y border-line bg-surface-2 px-3 py-1 font-mono text-[10.5px] font-semibold uppercase tracking-[0.06em] text-ink-faint"><span className="truncate">{f.root}</span><span>{f.rows.length} {f.rows.length === 1 ? 'version' : 'versions'}</span></div>
            {f.rows.map((r) => {
              const i = ++idx, sel = r.a.id === value, open = preview === r.a.id;
              return (
                <div key={r.a.id} className={cn('border-b border-line/60 last:border-b-0', i === active && 'bg-accent-tint/50')}>
                  <div className="flex items-start gap-1.5 pr-2">
                    <div id={`${uid}-o${i}`} data-idx={i} role="option" aria-selected={sel} tabIndex={-1} onMouseEnter={() => setActive(i)} onClick={() => onPick(r.a.id)}
                      style={{ paddingLeft: 12 + r.depth * 16 }} className={cn('min-w-0 flex-1 cursor-pointer py-2 pr-1', sel && 'border-l-2 border-accent')}>
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                        {r.depth > 0 && <span aria-hidden className="font-mono text-ink-faint">└</span>}
                        <span className="break-all font-mono text-[13px] font-bold">{r.a.id}</span>
                        <Chip tone={statusTone(r.a.status)}>{r.a.status}</Chip>
                        <Chip>{r.a.origin}</Chip>
                        {sel && <span className="font-mono text-[10.5px] font-semibold text-accent-ink">selected</span>}
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 font-mono text-[11px] text-ink-soft">
                        <span>{r.a.parent_id ? <>parent {r.a.parent_id}</> : 'root, no parent'}</span>
                        <span>{shortDate(r.a.created_at)}</span>
                        <span>{num(r.a.words)} words</span>
                        <span>{r.passRate != null ? `pass rate ${pct(r.passRate)}` : 'pass rate not measured'}</span>
                      </div>
                    </div>
                    <button type="button" aria-expanded={open} aria-label={`${open ? 'Hide' : 'View'} prompt of ${r.a.id}`} onClick={() => setPreview(open ? null : r.a.id)}
                      className="mt-1.5 inline-flex shrink-0 cursor-pointer items-center gap-0.5 rounded-full border border-line bg-surface px-2 py-0.5 text-[11px] font-semibold text-ink transition hover:border-accent hover:text-accent-ink">
                      {open ? <ChevronDown size={12} aria-hidden /> : <ChevronRight size={12} aria-hidden />}prompt
                    </button>
                  </div>
                  {open && <Preview id={r.a.id} />}
                </div>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}

export function VersionPicker({ value, onChange, label, variant = 'dropdown', ids, family, includeNoPrompt, className, maxHeight }: VersionPickerProps) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, '');
  const fam = useVersionFamilies(ids, includeNoPrompt);
  const agents = fam.agents;
  const families = useMemo(() => (family ? fam.families.filter((f) => f.root === family) : fam.families), [fam.families, family]);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const btn = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ top: number; left: number; width: number } | null>(null);
  const cur = useMemo(() => families.flatMap((f) => f.rows).find((r) => r.a.id === value), [families, value]);

  useLayoutEffect(() => {
    if (!open || variant !== 'dropdown' || !btn.current) return;
    const r = btn.current.getBoundingClientRect(), width = Math.min(560, window.innerWidth - 16);
    const below = window.innerHeight - r.bottom, up = below < 320 && r.top > below;
    setPos({ top: up ? Math.max(8, r.top - 4 - 400) : r.bottom + 4, left: Math.max(8, Math.min(r.left, window.innerWidth - width - 8)), width });
  }, [open, variant]);
  useEffect(() => {
    if (!open || variant !== 'dropdown') return;
    const down = (e: MouseEvent) => { const t = e.target as Node; if (!pop.current?.contains(t) && !btn.current?.contains(t)) setOpen(false); };
    const close = () => setOpen(false);
    document.addEventListener('mousedown', down); window.addEventListener('resize', close);
    return () => { document.removeEventListener('mousedown', down); window.removeEventListener('resize', close); };
  }, [open, variant]);

  const pick = (id: string) => { onChange(id); if (variant === 'dropdown') { setOpen(false); setQuery(''); btn.current?.focus(); } };

  if (agents.isLoading) return <div className={cn('text-[12.5px] text-ink-faint', className)} role="status">Loading versions...</div>;
  if (!families.length) return <div className={cn('text-[12.5px] text-ink-faint', className)}>No agent versions are registered yet.</div>;

  if (variant === 'list') {
    return (
      <div role="group" aria-label={label} className={cn('overflow-hidden rounded-xl border border-line bg-surface', className)}>
        <Options families={families} value={value} onPick={pick} query={query} setQuery={setQuery} uid={uid} maxHeight={maxHeight ?? 420} />
      </div>
    );
  }
  const curFam = value ? fam.rootOf(value) : undefined;
  const famId = family ?? curFam ?? families[0]?.root;
  const famRows = fam.families.find((f) => f.root === famId)?.rows ?? [];
  const pickAgent = (root: string) => { const rows = fam.families.find((f) => f.root === root)?.rows ?? []; const best = [...rows].sort((x, y) => (y.a.created_at ?? '').localeCompare(x.a.created_at ?? ''))[0]; if (best) onChange(best.a.id); };
  return (
    <div className={cn('flex min-w-0 flex-wrap items-center gap-2', className)}>
      {!family && fam.families.length > 1 && (
        <select aria-label={`${label} agent`} value={famId} onChange={(e) => pickAgent(e.target.value)} className="min-w-0 max-w-[150px] cursor-pointer rounded-btn border border-line bg-surface px-2.5 py-1.5 font-mono text-[12px] font-semibold text-ink transition hover:border-line-strong focus:border-accent">
          {fam.families.map((f) => <option key={f.root} value={f.root}>{f.root} ({f.rows.length})</option>)}
        </select>
      )}
      <div className="min-w-[150px] flex-1"><button ref={btn} type="button" aria-label={label} aria-haspopup="listbox" aria-expanded={open} onClick={() => setOpen((o) => !o)}
        className="flex w-full min-w-0 cursor-pointer items-center gap-2 rounded-btn border border-line bg-surface px-2.5 py-1.5 text-left transition hover:border-line-strong focus:border-accent">
        <span className="min-w-0 flex-1 truncate font-mono text-[12px] font-semibold text-ink">{value || 'Choose a version'}</span>
        {cur && <Chip tone={statusTone(cur.a.status)}>{cur.a.status}</Chip>}
        {cur && <span className="hidden font-mono text-[10.5px] text-ink-faint sm:inline">{num(cur.a.words)}w</span>}
        <ChevronDown size={14} aria-hidden className="shrink-0 text-ink-faint" />
      </button></div>
      {open && pos && createPortal(
        <div ref={pop} style={{ position: 'fixed', top: pos.top, left: pos.left, width: pos.width }} className="z-[60] overflow-hidden rounded-xl border border-line-strong bg-surface shadow-[0_24px_48px_-20px_var(--shadow-2)]">
          <Options families={famRows.length ? [{ root: famId!, rows: famRows }] : families} value={value} onPick={pick} query={query} setQuery={setQuery} uid={uid} maxHeight={maxHeight ?? 340} autoFocus onEscape={() => { setOpen(false); btn.current?.focus(); }} />
        </div>, document.body)}
    </div>
  );
}
