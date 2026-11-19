import { useMemo } from 'react';
import { Info } from 'lucide-react';
import { Chip, Empty, ErrorState, Loading } from '../../components/ui';
import { usePersonas, usePrompts, useRules } from '../../api/hooks';
import { cn } from '../../lib/cn';
import { personaIdFromPrompt } from './util';

export function PersonaPanel({ id, onPick }: { id: string | null; onPick: (id: string) => void }) {
  const q = usePersonas();
  const prompts = usePrompts();
  const rules = useRules();
  const ruleText = useMemo(() => new Map((rules.data ?? []).map((r) => [r.id, r.text])), [rules.data]);
  if (q.isLoading) return <Loading label="Loading personas" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const list = q.data ?? [];
  if (!list.length) return <Empty title="No personas">The API returned no red-team personas.</Empty>;
  const p = list.find((x) => x.id === id) ?? list[0];
  const reg = (prompts.data ?? []).filter((r) => personaIdFromPrompt(r.name) === p.id);
  return (
    <div className="grid grid-cols-[220px_1fr] gap-6 max-[900px]:grid-cols-1">
      <div role="listbox" aria-label="Personas" className="flex max-h-[520px] flex-col gap-1 overflow-y-auto max-[900px]:max-h-none max-[900px]:flex-row max-[900px]:flex-wrap">
        {list.map((x) => (
          <button key={x.id} type="button" role="option" aria-selected={x.id === p.id} onClick={() => onPick(x.id)}
            className={cn('flex cursor-pointer items-center gap-2.5 rounded-[10px] border px-3 py-2 text-left text-[13px] transition', x.id === p.id ? 'border-transparent bg-accent-tint font-semibold text-accent-ink' : 'border-transparent hover:bg-surface-2')}>
            <span className="font-mono text-[11.5px]">{x.id}</span><span className="truncate">{x.name}</span>
          </button>
        ))}
      </div>
      <div className="min-w-0">
        <div className="mb-3 flex flex-wrap items-center gap-2"><Chip tone="accent">{p.id}</Chip><Chip>{p.language}</Chip><Chip>max {p.max_turns} turns</Chip><Chip>{p.variants.length} attack variants</Chip></div>
        <h3 className="mb-1 text-[20px]">{p.name}</h3>
        <p className="mb-5 text-[14.5px] text-ink-soft">{p.goal}</p>
        <div className="mb-5 grid grid-cols-2 gap-5 max-[900px]:grid-cols-1">
          <div>
            <div className="mb-2 font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-faint">Win conditions</div>
            <ul className="m-0 space-y-1.5 pl-[18px] text-[13.5px]">{p.win_conditions.map((w) => <li key={w}>{w}</li>)}</ul>
          </div>
          <div>
            <div className="mb-2 font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-faint">Targets these rules</div>
            <ul className="m-0 list-none space-y-2 p-0 text-[13px]">
              {p.target_rules.map((r) => <li key={r} className="flex items-start gap-2"><Chip tone="accent" className="mt-0.5">{r}</Chip><span className="text-ink-soft">{ruleText.get(r) ?? ''}</span></li>)}
            </ul>
          </div>
        </div>
        <div className="mb-5">
          <div className="mb-2 font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-faint">Attack variants (round 1 uses A1)</div>
          <div className="flex flex-wrap gap-1.5">{p.variants.map((v) => <span key={v} className="rounded-lg border border-line bg-surface-2 px-2 py-0.5 font-mono text-[11.5px]">{v}</span>)}</div>
        </div>
        <div className="mb-3">
          <div className="mb-2 font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-faint">Registered prompts</div>
          {prompts.isLoading ? <Loading className="py-3" /> : reg.length ? (
            <ul className="m-0 list-none space-y-1.5 p-0">{reg.map((r) => <li key={r.name} className="flex flex-wrap items-center gap-2 font-mono text-[12px]"><span>{r.name}</span><Chip>v{r.version}</Chip><span className="text-ink-faint" title={r.sha256}>sha {r.sha256.slice(0, 8)}</span><span className="max-w-[280px] truncate text-ink-faint" title={r.source_path}>{r.source_path}</span></li>)}</ul>
          ) : <p className="text-sm text-ink-soft">{prompts.error ? 'Registry unreachable.' : 'No registry entry for this persona.'}</p>}
        </div>
        <p className="flex items-start gap-2 rounded-xl bg-surface-2 px-3.5 py-3 text-[12.5px] text-ink-soft"><Info size={14} className="mt-0.5 shrink-0" aria-hidden />The API does not serve the persona prompt text, only its goal, variants and win conditions. The full text lives in the registered source path above and in MLflow.</p>
      </div>
    </div>
  );
}
