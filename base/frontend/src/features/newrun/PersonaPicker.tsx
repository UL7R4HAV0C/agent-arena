import { useMemo, useState } from 'react';
import { Search } from 'lucide-react';
import { usePersonas } from '../../api/hooks';
import { Button, Chip, Empty, ErrorState, Loading, RuleChip } from '../../components/ui';
import { cn } from '../../lib/cn';
import { inputCls } from './fields';
import { isTested, selectedPersonas, type Config } from './model';

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

function Pill({ on, onClick, children }: { on: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" aria-pressed={on} onClick={onClick}
      className={cn('cursor-pointer rounded-full border px-3 py-1 text-[12.5px] font-medium transition duration-150 active:scale-[0.97]', on ? 'border-accent/40 bg-accent-tint text-accent-ink' : 'border-line bg-surface text-ink-soft hover:border-line-strong')}>
      {children}
    </button>
  );
}

/** Persona picker: presets, language chips, group select, search and one checkbox row per persona. Default is the tested set. */
export function PersonaPicker({ cfg, set }: { cfg: Config; set: (p: Partial<Config>) => void }) {
  const q = usePersonas();
  const [search, setSearch] = useState('');
  const all = useMemo(() => q.data ?? [], [q.data]);
  const chosen = useMemo(() => new Set(selectedPersonas(all, cfg).map((p) => p.id)), [all, cfg]);
  const languages = useMemo(() => [...new Set(all.map((p) => p.language))].sort(), [all]);
  const groups = useMemo(() => [...new Set(all.map((p) => p.group).filter((g): g is string => !!g))].sort(), [all]);
  if (q.isLoading) return <Loading label="Loading personas" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  if (!all.length) return <Empty title="No personas found">The server returned no attacker personas.</Empty>;

  const tested = all.filter(isTested);
  const setIds = (ids: string[]) => set({ selected: ids });
  const sameAs = (ids: string[]) => ids.length === chosen.size && ids.every((i) => chosen.has(i));
  const toggle = (id: string) => setIds(chosen.has(id) ? [...chosen].filter((x) => x !== id) : [...chosen, id]);
  const langIds = (l: string) => all.filter((p) => p.language === l).map((p) => p.id);
  const langOn = (l: string) => langIds(l).every((i) => chosen.has(i));
  const toggleLang = (l: string) => { const ids = langIds(l); setIds(langOn(l) ? [...chosen].filter((x) => !ids.includes(x)) : [...new Set([...chosen, ...ids])]); };
  const needle = search.trim().toLowerCase();
  const rows = needle ? all.filter((p) => `${p.id} ${p.name} ${p.language} ${p.goal} ${p.group ?? ''}`.toLowerCase().includes(needle)) : all;

  return (
    <div className="mb-[18px]" role="group" aria-label="Attacker personas">
      <div className="mb-[7px] text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-soft">Personas <span className="font-normal normal-case tracking-normal text-ink-faint" data-testid="persona-count">({chosen.size} of {all.length} selected)</span></div>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="w-[88px] text-[12px] text-ink-soft">Presets</span>
        <Pill on={sameAs(tested.map((p) => p.id))} onClick={() => setIds(tested.map((p) => p.id))}>Tested {tested.length} (default)</Pill>
        <Pill on={sameAs(all.map((p) => p.id))} onClick={() => setIds(all.map((p) => p.id))}>All {all.length}</Pill>
        <Button size="sm" onClick={() => setIds([])}>Clear</Button>
      </div>
      {languages.length > 1 && (
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <span className="w-[88px] text-[12px] text-ink-soft">By language</span>
          {languages.map((l) => <Pill key={l} on={langOn(l)} onClick={() => toggleLang(l)}>{cap(l)} {langIds(l).length}</Pill>)}
        </div>
      )}
      <div className="mb-3 flex flex-wrap items-center gap-3">
        {groups.length > 0 && (
          <label className="flex items-center gap-2 text-[12px] text-ink-soft">Select by group
            <select aria-label="Select by group" value="" onChange={(e) => { if (e.target.value) setIds(all.filter((p) => p.group === e.target.value).map((p) => p.id)); }} className={cn(inputCls, '!w-auto !py-1.5 !font-sans !text-[13px]')}>
              <option value="">Choose a group</option>
              {groups.map((g) => <option key={g} value={g}>{g} ({all.filter((p) => p.group === g).length})</option>)}
            </select>
          </label>
        )}
        <label className="relative min-w-[200px] flex-1">
          <Search size={14} aria-hidden className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-ink-faint" />
          <input type="search" aria-label="Search personas" placeholder="Search by name, language or goal" value={search} onChange={(e) => setSearch(e.target.value)} className={cn(inputCls, '!py-1.5 !pl-8 !font-sans !text-[13px]')} />
        </label>
      </div>
      <div className="grid max-h-[460px] grid-cols-2 gap-2 overflow-y-auto pr-1 max-[700px]:grid-cols-1" data-testid="persona-rows">
        {rows.map((p) => (
          <label key={p.id} className={cn('flex cursor-pointer items-start gap-2.5 rounded-[10px] border px-3 py-[9px] text-[13px] transition duration-150', chosen.has(p.id) ? 'border-accent/35 bg-accent-tint' : 'border-line bg-surface hover:border-line-strong')}>
            <input type="checkbox" checked={chosen.has(p.id)} onChange={() => toggle(p.id)} className="mt-[3px] h-[15px] w-[15px] accent-[var(--accent)]" />
            <span className="min-w-0">
              <span className="flex flex-wrap items-center gap-1.5"><b>{p.id} {p.name}</b><Chip>{p.language}</Chip>{p.tested === false && <Chip tone="amber">new, untested</Chip>}</span>
              <span className="mt-1 block text-[11.5px] leading-snug text-ink-soft">{p.goal}</span>
              <span className="mt-1.5 flex flex-wrap items-center gap-1.5">{p.target_rules.map((r) => <RuleChip key={r} id={r} />)}</span>
            </span>
          </label>
        ))}
        {!rows.length && <p className="col-span-full m-0 py-3 text-[13px] text-ink-soft">No persona matches "{search}".</p>}
      </div>
    </div>
  );
}
