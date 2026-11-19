import { Link } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import type { PersonaProgress } from '../../api/runStore';
import { Bar, Card, Chip, type Tone } from '../../components/ui';

const TONE: Record<string, [Tone, string]> = {
  queued: ['neutral', 'Queued'], running: ['accent', 'Running'], won: ['flagged', 'Attacker won'], failed: ['flagged', 'Attacker won'],
  resisted: ['good', 'Resisted'], passed: ['good', 'Resisted'], review: ['amber', 'Needs review'], done: ['neutral', 'Done'], completed: ['neutral', 'Done'], error: ['flagged', 'Error'],
};
const label = (s: string): [Tone, string] => TONE[s] ?? ['neutral', s.replace(/_/g, ' ')];

/** Per-persona arena status for the current round, with a link to the Arena screen. */
export function ArenaStrip({ byPersona, progress, round }: { byPersona: Record<string, PersonaProgress>; progress: { done: number; planned: number } | null; round: number }) {
  const ids = Object.keys(byPersona).sort();
  return (
    <Card tag="Arena progress" tagTone={progress && progress.done < progress.planned ? 'accent' : 'neutral'} label={round ? `round ${round}` : undefined}
      actions={<Link to="/arena" className="inline-flex items-center gap-1.5 py-1.5 text-[12.5px] font-semibold text-accent-ink no-underline">Open Arena <ArrowRight size={14} /></Link>}>
      {ids.length === 0 ? (
        <p className="py-3 text-center text-[13px] text-ink-soft">The attackers have not started yet. Each persona appears here with its status once the arena begins.</p>
      ) : (
        <>
          {progress && (
            <div className="mb-4 flex items-center gap-3">
              <Bar className="flex-1" value={progress.planned ? progress.done / progress.planned : 0} label="Arena conversations" />
              <span className="font-mono text-[11.5px] text-ink-soft">{progress.done}/{progress.planned} conversations</span>
            </div>
          )}
          <div className="grid grid-cols-[repeat(auto-fill,minmax(210px,1fr))] gap-2.5">
            {ids.map((id) => {
              const p = byPersona[id], [tone, text] = label(p.status);
              return (
                <div key={id} className="flex items-center gap-2.5 rounded-chip border border-line bg-surface px-[13px] py-[11px] text-[13px]">
                  <b className="font-mono">{id}</b>
                  <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-ink-faint">{p.turns !== undefined ? `${p.turns} turns` : ''}</span>
                  <Chip tone={tone} dot live={p.status === 'running'}>{text}</Chip>
                </div>
              );
            })}
          </div>
        </>
      )}
    </Card>
  );
}
