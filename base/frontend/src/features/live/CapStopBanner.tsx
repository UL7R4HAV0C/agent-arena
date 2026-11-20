import { Banner } from '../../components/ui';
import type { Run, RunEvent } from '../../api/types';

const WORDS: Record<string, string> = {
  cost_cap_reached: 'Stopped: cost cap reached. The run spent the Max cost (USD) you set and stopped by itself.',
  time_cap_reached: 'Stopped: time cap reached. The run ran for the Max time (minutes) you set and stopped by itself.',
};

/** The cap reason (cost_cap_reached / time_cap_reached) from the run's events or summary, if the run ended because of it. */
export function capStopReason(run: Pick<Run, 'summary' | 'error' | 'status'>, events: RunEvent[]): string | null {
  for (let i = events.length - 1; i >= 0; i--) {
    const p = events[i].payload as Record<string, unknown>;
    for (const v of [p?.reason, p?.stop_reason, p?.end_reason]) if (typeof v === 'string' && WORDS[v]) return v;
  }
  const s = run.summary as Record<string, unknown> | null;
  for (const v of [s?.stop_reason, s?.reason, run.error]) if (typeof v === 'string') { const k = Object.keys(WORDS).find((w) => v.includes(w)); if (k) return k; }
  return null;
}

export function CapStopBanner({ run, events, className }: { run: Run; events: RunEvent[]; className?: string }) {
  const why = capStopReason(run, events);
  if (!why || ['running', 'queued', 'paused'].includes(run.status)) return null;
  return <Banner tone="warn" flush className={className ?? 'mb-[18px]'}><b>{WORDS[why]}</b> Results so far are kept. Start a new run with a higher limit to go further.</Banner>;
}
