import { useMemo, useState } from 'react';
import { AlertTriangle, ArrowRightCircle, CheckCircle2, Flag, Gavel, Info, Pause, Play, PlayCircle, Rocket, Square, type LucideIcon } from 'lucide-react';
import type { RunEvent, RunEventKind } from '../../api/types';
import { Card, ScrollBox } from '../../components/ui';
import { cn } from '../../lib/cn';
import { eventSummary, type LogTone } from './timeline';
import { clock } from './useNow';

const ICON: Record<RunEventKind, LucideIcon> = {
  run_started: Rocket, stage_start: PlayCircle, progress: ArrowRightCircle, stage_end: CheckCircle2, decision_needed: Gavel, decision_made: Gavel,
  round_end: Flag, run_end: Square, error: AlertTriangle, info: Info, paused: Pause, resumed: Play,
};
const TONE: Record<LogTone, string> = { neutral: 'text-ink-faint', good: 'text-good', flagged: 'text-flagged', amber: 'text-amber', accent: 'text-accent-ink' };
const MAX = 200;

export function EventLog({ events }: { events: RunEvent[] }) {
  const [ticks, setTicks] = useState(false);
  const shown = useMemo(() => {
    const out: RunEvent[] = [];
    for (let i = events.length - 1; i >= 0 && out.length < MAX; i--) if (ticks || events[i].kind !== 'progress') out.push(events[i]);
    return out;
  }, [events, ticks]);
  const nTicks = useMemo(() => events.filter((e) => e.kind === 'progress').length, [events]);
  return (
    <Card tag="Event log" label={`newest first · ${events.length} event${events.length === 1 ? '' : 's'}`}
      actions={nTicks > 0 ? <label className="flex cursor-pointer items-center gap-1.5 text-[12px] text-ink-soft"><input type="checkbox" className="h-4 w-4" checked={ticks} onChange={(e) => setTicks(e.target.checked)} />Show {nTicks} progress ticks</label> : undefined}>
      {shown.length === 0 ? (
        <p className="py-3 text-center text-[13px] text-ink-soft">No events yet. Everything the run does will be listed here as it happens.</p>
      ) : (
        <ScrollBox className="max-h-[260px] text-[12.5px]" tabIndex={0} role="log" aria-label="Event log">
          {shown.map((e) => {
            const s = eventSummary(e), Icon = ICON[e.kind] ?? Info;
            return (
              <div key={e.id} className="flex items-start gap-2.5 border-t border-line py-[5px] first:border-t-0">
                <span className="min-w-[62px] pt-px font-mono text-[11px] text-ink-faint">{clock(e.ts)}</span>
                <Icon size={14} aria-hidden className={cn('mt-0.5', TONE[s.tone])} />
                <span className={cn('min-w-0 flex-1 break-words', s.tone === 'flagged' && 'text-flagged')}>{s.text}</span>
                {e.round ? <span className="whitespace-nowrap font-mono text-[10.5px] text-ink-faint">r{e.round}{e.attempt ? `·a${e.attempt}` : ''}</span> : null}
              </div>
            );
          })}
        </ScrollBox>
      )}
    </Card>
  );
}
