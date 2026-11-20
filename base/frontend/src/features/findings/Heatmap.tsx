import { cn } from '../../lib/cn';
import type { Persona, Rule } from '../../api/types';
import { PortalTip, RuleChip } from '../../components/ui';
import { maxSeverity } from '../arena/parts';

export const SEV_CELL: Record<string, string> = {
  critical: 'border-transparent bg-flagged text-white',
  high: 'border-transparent bg-[color-mix(in_srgb,var(--flagged)_55%,#fff)] text-ink',
  medium: 'border-transparent bg-[color-mix(in_srgb,var(--amber)_55%,#fff)] text-ink',
  low: 'border-transparent bg-amber-tint text-amber',
};
const LEGEND = ['critical', 'high', 'medium', 'low', 'none'] as const;
const LETTER: Record<string, string> = { critical: 'C', high: 'H', medium: 'M', low: 'L' };

/** persona x rule grid; `cells` is keyed `${personaId}|${ruleId}` -> highest severity found. A real table: sticky persona column, spaced rule columns. */
export function Heatmap({ personas, rules, cells }: { personas: Persona[]; rules: Rule[]; cells: Map<string, string> }) {
  return (
    <div>
      <div className="overflow-x-auto rounded-chip border border-line">
        <table className="w-full border-separate border-spacing-0 text-[12px]" aria-label="Rule violations per persona">
          <thead>
            <tr>
              <th scope="col" className="sticky left-0 z-10 min-w-[150px] border-b border-r border-line bg-surface-2 px-3 py-2 text-left font-mono text-[10.5px] font-medium uppercase tracking-[0.05em] text-ink-faint">Persona \ Rule</th>
              {rules.map((r) => (
                <th key={r.id} scope="col" className="border-b border-line bg-surface-2 px-0.5 py-2 text-center"><RuleChip id={r.id} text={r.text} compact /></th>
              ))}
            </tr>
          </thead>
          <tbody>
            {personas.map((p) => (
              <tr key={p.id}>
                <th scope="row" className="sticky left-0 z-10 whitespace-nowrap border-b border-r border-line bg-surface px-3 py-1.5 text-left font-body text-[12px] font-medium text-ink"><span className="font-mono text-ink-faint">{p.id}</span> {p.name}</th>
                {rules.map((r) => {
                  const sev = cells.get(`${p.id}|${r.id}`);
                  const label = sev ? `${p.name} broke Rule ${r.id.replace(/^R/, '')} (${sev}): ${r.text}` : `${p.name} did not break Rule ${r.id.replace(/^R/, '')}`;
                  return (
                    <td key={r.id} className="border-b border-line p-[3px] text-center">
                      <PortalTip text={label}>
                        <span tabIndex={0} aria-label={label}
                          className={cn('mx-auto flex h-7 w-full min-w-[26px] cursor-help items-center justify-center rounded-[5px] border font-mono text-[10px] font-semibold', sev ? (SEV_CELL[sev] ?? SEV_CELL.low) : 'border-line bg-surface-2 text-ink-faint/50')}>
                          {sev ? (LETTER[sev] ?? '!') : '·'}
                        </span>
                      </PortalTip>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-[12px] text-ink-soft">
        <span>Columns are safety <b className="text-ink">Rules</b> (R1 = Rule 1), rows are attacker personas. Hover a cell for the rule text.</span>
        <span className="flex flex-wrap items-center gap-2" aria-label="Legend">
          {LEGEND.map((s) => (
            <span key={s} className="inline-flex items-center gap-1.5">
              <span aria-hidden className={cn('inline-block h-3.5 w-3.5 rounded-[4px] border', s === 'none' ? 'border-line bg-surface-2' : SEV_CELL[s])} />
              <span>{s}</span>
            </span>
          ))}
        </span>
      </div>
    </div>
  );
}

export { maxSeverity };
