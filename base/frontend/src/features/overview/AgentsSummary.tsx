import { Link } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import { Card, Chip, Loading } from '../../components/ui';
import { pct } from '../../lib/format';
import { useAgentFamilies } from '../agents/useAgentFamilies';

/** Compact "how many agents do we test" card for the Overview. Hidden while loading fails, never faked. */
export function AgentsSummary() {
  const { families, totalAgents, totalVersions, loading, error } = useAgentFamilies();
  if (error) return null;
  return (
    <Card tag="Agents" label={loading ? undefined : `${totalAgents} ${totalAgents === 1 ? 'agent' : 'agents'} · ${totalVersions} versions · any origin`}
      actions={<Link to="/agents" className="inline-flex items-center gap-1 text-[12.5px] font-semibold text-accent-ink no-underline">All agents<ArrowRight size={13} aria-hidden /></Link>}>
      {loading ? <Loading label="Loading agents" /> : (
        <ul className="m-0 grid list-none grid-cols-2 gap-2.5 p-0 max-[700px]:grid-cols-1">
          {families.slice(0, 4).map((f) => (
            <li key={f.id}>
              <Link to="/agents" className="flex items-center justify-between gap-3 rounded-[10px] border border-line bg-surface-2 px-3.5 py-2.5 text-ink no-underline transition hover:border-accent">
                <span className="min-w-0"><span className="block truncate font-mono text-[13.5px] font-bold">{f.id}</span><span className="text-[12px] text-ink-soft">{f.versions} {f.versions === 1 ? 'version' : 'versions'} · latest <span className="font-mono">{f.latest}</span></span></span>
                <span className="flex shrink-0 items-center gap-2">{f.passRate != null && <span className="font-mono text-[12px] text-ink-soft">{pct(f.passRate)}</span>}<Chip tone={f.kind === 'url' ? 'accent' : f.origin === 'DB' ? 'good' : 'neutral'}>{f.origin}</Chip></span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
