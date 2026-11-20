/** Small "Coach" card for Live and Arena: what the coach did for this run, with a link to the Coach screen. Hidden when the endpoint is missing. */
import { Link } from 'react-router-dom';
import { ArrowRight, GraduationCap } from 'lucide-react';
import { Card } from '../../components/ui';
import { useCoach } from '../../api/hooks';
import { num } from '../../lib/format';

export function CoachCard({ runId }: { runId?: string | null }) {
  const q = useCoach(runId);
  const d = q.data;
  if (!d) return null;
  const added = d.rounds.reduce((s, r) => s + r.tactics_added.length, 0);
  return (
    <Card tag={<span className="inline-flex items-center gap-1.5"><GraduationCap size={12} />Coach</span>} tagTone="accent" label={d.role.model || d.role.provider}
      actions={<Link to="/coach" className="inline-flex items-center gap-1 text-[12.5px] font-semibold text-accent-ink no-underline hover:underline">Open Coach<ArrowRight size={12} aria-hidden /></Link>}>
      <p className="m-0 text-[13.5px] text-ink-soft">
        {d.rounds.length
          ? <><b className="text-ink">{d.rounds.length}</b> coach {d.rounds.length === 1 ? 'round' : 'rounds'} so far, <b className="text-ink">{added}</b> new {added === 1 ? 'tactic' : 'tactics'} written, {num(d.usage?.calls ?? 0)} LLM calls. It learns from verified failures and never sees the judge&rsquo;s text.</>
          : 'The coach has not run for this run yet. It writes new attack tactics between rounds, from verified failures only.'}
      </p>
    </Card>
  );
}
