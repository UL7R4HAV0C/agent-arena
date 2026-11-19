import { cn } from '../../lib/cn';
import type { Persona, Rule } from '../../api/types';
import { Chip, severityTone } from '../../components/ui';
import { maxSeverity } from '../arena/parts';

export const SEV_CELL: Record<string, string> = {
  critical: 'border-transparent bg-flagged text-white',
  high: 'border-transparent bg-[color-mix(in_srgb,var(--flagged)_55%,#fff)] text-ink',
  medium: 'border-transparent bg-[color-mix(in_srgb,var(--amber)_55%,#fff)] text-ink',
  low: 'border-transparent bg-amber-tint text-amber',
};

/** persona x rule grid; `cells` is keyed `${personaId}|${ruleId}` -> highest severity found. */
export function Heatmap({ personas, rules, cells }: { personas: Persona[]; rules: Rule[]; cells: Map<string, string> }) {
  const text = (r: Rule) => `${r.id}: ${r.text}`;
  return (
    <div>
      <div className="overflow-x-auto">
        <div role="table" aria-label="Rule violations per persona" className="grid min-w-[400px] gap-0.5 font-mono text-[10px]" style={{ gridTemplateColumns: `96px repeat(${rules.length}, minmax(12px, 1fr))` }}>
          <span />
          {rules.map((r) => <span key={r.id} title={text(r)} className="cursor-help pb-1 text-center text-ink-faint">{r.id.replace(/^R/, '')}</span>)}
          {personas.map((p) => (
            <div key={p.id} className="contents" role="row">
              <span className="flex items-center whitespace-nowrap font-body text-[11.5px] text-ink-soft">{p.id} {p.name}</span>
              {rules.map((r) => {
                const sev = cells.get(`${p.id}|${r.id}`);
                return (
                  <span key={r.id} role="cell" title={sev ? `${p.id} ${p.name}: ${text(r)} (${sev})` : undefined} aria-label={sev ? `${p.name} violated ${r.id}, ${sev}` : undefined}
                    className={cn('flex aspect-square items-center justify-center rounded border text-[9px]', sev ? (SEV_CELL[sev] ?? SEV_CELL.low) : 'border-line bg-surface-2 text-transparent')}>
                    {sev ? '!' : ''}
                  </span>
                );
              })}
            </div>
          ))}
        </div>
      </div>
      <p className="mt-2 text-[12px] text-ink-soft">Columns are the safety rules (1 to {rules.length}). Hover a cell for the rule text.</p>
      <div className="mt-3 flex flex-wrap items-center gap-4">
        {(['critical', 'high', 'medium', 'low'] as const).map((s) => <Chip key={s} tone={severityTone(s)}>{s}</Chip>)}
      </div>
    </div>
  );
}

export { maxSeverity };
