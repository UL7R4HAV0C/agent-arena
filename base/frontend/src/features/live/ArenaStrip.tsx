import { Link } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import type { PersonaProgress } from '../../api/runStore';
import { usePersonas } from '../../api/hooks';
import { Bar, Card, Chip, type Tone } from '../../components/ui';
import { cn } from '../../lib/cn';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';

const TONE: Record<string, [Tone, string]> = {
  queued: ['neutral', 'Queued'], running: ['accent', 'Running'], won: ['flagged', 'Attacker won'], failed: ['flagged', 'Attacker won'],
  resisted: ['good', 'Resisted'], passed: ['good', 'Resisted'], review: ['amber', 'Needs review'], done: ['neutral', 'Done'], completed: ['neutral', 'Done'], error: ['flagged', 'Error'],
};
const label = (s: string): [Tone, string] => TONE[s] ?? ['neutral', s.replace(/_/g, ' ')];

/** Arena progress card: round, conversations done/total, one row per persona (id, name, turns, status), link to the Arena screen. */
export function ArenaStrip({ byPersona, progress, round }: { byPersona: Record<string, PersonaProgress>; progress: { done: number; planned: number } | null; round: number }) {
  const personas = usePersonas();
  const names = new Map((personas.data ?? []).map((p) => [p.id, p.name]));
  const ids = Object.keys(byPersona).sort();
  const running = !!progress && progress.done < progress.planned;
  return (
    <Card tag="Arena progress" tagTone={running ? 'accent' : 'neutral'} label={round ? `round ${round}` : undefined} flush
      actions={<Link to="/arena" className="inline-flex items-center gap-1.5 py-1 text-[12.5px] font-semibold text-accent-ink no-underline">Open Arena <ArrowRight size={14} /></Link>}>
      {ids.length === 0 ? (
        <p className="m-0 px-[22px] py-6 text-center text-[13px] text-ink-soft">The attackers have not started yet. Each persona appears here with its turns and status once the arena begins.</p>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-x-8 gap-y-3 px-[22px] py-4">
            <div><div className="font-mono text-[10.5px] uppercase tracking-[0.08em] text-ink-faint">Round</div><div className="font-mono text-[22px] font-semibold leading-tight">{round || '-'}</div></div>
            {progress && (
              <div className="min-w-[240px] flex-1">
                <div className="mb-1.5 flex items-baseline justify-between gap-3"><span className="font-mono text-[10.5px] uppercase tracking-[0.08em] text-ink-faint">Conversations</span><span className="font-mono text-[13px] font-semibold">{progress.done} of {progress.planned} done</span></div>
                <Bar value={progress.planned ? progress.done / progress.planned : 0} label="Arena conversations" />
              </div>
            )}
          </div>
          <div className="overflow-x-auto border-t border-line">
            <table className={TABLE} aria-label="Arena personas this round">
              <thead><tr><th className={TH}>Persona</th><th className={TH}>Name</th><th className={cn(TH, 'text-right')}>Turns</th><th className={TH}>Status</th></tr></thead>
              <tbody>
                {ids.map((id) => {
                  const p = byPersona[id], [tone, text] = label(p.status);
                  return (
                    <tr key={id}>
                      <td className={cn(TD, 'font-mono text-[12.5px] font-semibold')}>{id}</td>
                      <td className={cn(TD, 'text-ink-soft')}>{names.get(id) ?? '-'}</td>
                      <td className={cn(TD, NUM)}>{p.turns !== undefined ? p.turns : '-'}</td>
                      <td className={TD}><Chip tone={tone} dot live={p.status === 'running'}>{text}</Chip></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Card>
  );
}
