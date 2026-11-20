import type { Run, RunEvent, RunStatus } from '../../api/types';
import type { Tone } from '../ui';
import { stageLabel } from '../../features/live/timeline';

export const STATUS_TONE: Record<RunStatus, Tone> = { queued: 'neutral', running: 'good', paused: 'amber', awaiting_decision: 'amber', completed: 'good', stopped: 'neutral', failed: 'flagged', killed: 'flagged', interrupted: 'amber' };
export const STATUS_LABEL: Record<RunStatus, string> = { queued: 'Queued', running: 'Running', paused: 'Paused', awaiting_decision: 'Waiting for you', completed: 'Completed', stopped: 'Stopped', failed: 'Failed', killed: 'Killed', interrupted: 'Interrupted' };
export const isActiveStatus = (s?: RunStatus) => s === 'running' || s === 'awaiting_decision';

/** One-line description of the newest event (for the run bar ticker). */
export function tickerText(run: Run | null, events: RunEvent[]): string {
  if (!run) return '';
  if (run.status === 'awaiting_decision') return run.pending_decision?.kind === 'baseline_low' ? 'Baseline pass rate is low: continue or stop?' : run.pending_decision?.kind === 'next_cycle' ? 'The gate did not pass: run the next cycle or stop?' : 'A patch is ready: your decision is needed.';
  if (run.status === 'paused') return `Paused at a stage boundary${run.stage ? `, next: ${stageLabel(run.stage)}` : ''}. Resume to continue.`;
  const e = events[events.length - 1];
  if (!e) return run.stage ? `${stageLabel(run.stage)}` : 'starting';
  const p = e.payload as Record<string, unknown>;
  const msg = typeof p.message === 'string' ? p.message : null;
  const stage = stageLabel(e.stage);
  switch (e.kind) {
    case 'stage_start': return `${stage} started`;
    case 'stage_end': return `${stage} finished`;
    case 'progress': return `${stage} in progress`;
    case 'decision_needed': return 'decision needed';
    case 'decision_made': return 'decision recorded';
    case 'round_end': return `round ${String(p.round ?? '')} finished`;
    case 'run_end': return `run ${String(p.status ?? 'ended')}`;
    case 'error': return msg ? `error: ${msg}` : 'error';
    default: return msg ?? e.kind.replace('_', ' ');
  }
}
