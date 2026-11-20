import { Card, Chip, type Tone } from '../../components/ui';
import { deciderText, type DecisionHistoryRow } from './helpers';
import { tzLabel } from '../../lib/tz';

const ACTION: Record<string, { label: string; tone: Tone }> = {
  go: { label: 'recommendation accepted', tone: 'good' }, edit: { label: 'edited by a human', tone: 'accent' }, reject: { label: 'patch rejected', tone: 'flagged' },
  continue: { label: 'continued anyway', tone: 'amber' }, next_round: { label: 'next cycle started', tone: 'accent' }, stop: { label: 'run stopped', tone: 'flagged' },
};

export function DecisionHistory({ rows }: { rows: DecisionHistoryRow[] }) {
  return (
    <Card tag="Decisions in this run" label={`${rows.length} decided`} flush>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-[13px]">
          <thead><tr>{[`when (${tzLabel()})`, 'kind', 'round', 'version', 'outcome', 'decided by'].map((h) => <th key={h} className="whitespace-nowrap border-b border-line bg-surface-2 px-3.5 py-2.5 text-left font-mono text-[10.5px] font-medium uppercase tracking-[0.05em] text-ink-faint">{h}</th>)}</tr></thead>
          <tbody>
            {rows.map((r) => {
              const a = ACTION[r.action] ?? { label: r.action, tone: 'neutral' as Tone };
              return (
                <tr key={r.id} className="hover:bg-surface-2">
                  <td className="whitespace-nowrap border-t border-line px-3.5 py-[11px] font-mono text-xs text-ink-soft">{new Date(r.ts).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}</td>
                  <td className="border-t border-line px-3.5 py-[11px]">{r.kind === 'baseline_low' ? 'baseline' : r.kind === 'next_cycle' ? 'next cycle' : 'patch'}</td>
                  <td className="border-t border-line px-3.5 py-[11px] font-mono">{r.round != null ? `round ${r.round}` : '-'}{r.attempt ? `, attempt ${r.attempt}` : ''}</td>
                  <td className="border-t border-line px-3.5 py-[11px] font-mono text-xs">{r.editedVersion ?? r.patchVersion ?? '-'}</td>
                  <td className="border-t border-line px-3.5 py-[11px]"><Chip tone={a.tone}>{a.label}</Chip></td>
                  <td className="border-t border-line px-3.5 py-[11px] text-ink-soft">{r.decidedBy ? deciderText(r.decidedBy) : '-'}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
