import type { CompareDelta, RunSummary } from '../../api/types';
import type { Tone } from '../../components/ui';
import { timeAgo } from '../../lib/format';

/** "bb-v0 · 2h ago · 56eb03b3" for run pickers. */
export const runLabel = (r: Pick<RunSummary, 'id' | 'start_version' | 'started_at' | 'status'>) => `${r.start_version} · ${timeAgo(r.started_at)} · ${r.id.slice(0, 8)} · ${r.status}`;

export const DELTA_META: Record<CompareDelta, { label: string; tone: Tone; blurb: string }> = {
  fixed: { label: 'fixed', tone: 'good', blurb: 'failed in A, passes in B' },
  regressed: { label: 'regressed', tone: 'flagged', blurb: 'passed in A, fails in B' },
  same: { label: 'same', tone: 'neutral', blurb: 'same outcome in both runs' },
  'n/a': { label: 'not comparable', tone: 'neutral', blurb: 'one side was not run or needed review' },
};
export const OUTCOME_TONE = (o: string | null): Tone => (o === 'failed' ? 'flagged' : o === 'passed' ? 'good' : o === 'review' ? 'amber' : 'neutral');
export const OUTCOME_LABEL = (o: string | null) => (o === 'failed' ? 'failed' : o === 'passed' ? 'passed' : o === 'review' ? 'needs review' : 'not run');
export const SEVERITIES = ['critical', 'high', 'medium', 'low'] as const;
