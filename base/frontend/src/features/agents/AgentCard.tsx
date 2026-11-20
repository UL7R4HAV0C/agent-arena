import { useState } from 'react';
import { Link } from 'react-router-dom';
import { VersionPicker } from '../../components/VersionPicker';
import { BookMarked, CirclePlus, GitBranch, MessageSquare } from 'lucide-react';
import { Chip } from '../../components/ui';
import { pct, timeAgo } from '../../lib/format';
import type { AgentFamily } from './useAgentFamilies';

const link = 'inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1.5 text-[12.5px] font-semibold text-ink no-underline transition hover:border-accent hover:text-accent-ink active:scale-[0.97]';

function Fact({ k, children }: { k: string; children: React.ReactNode }) {
  return <div className="min-w-0"><div className="font-mono text-[10.5px] uppercase tracking-[0.06em] text-ink-faint">{k}</div><div className="mt-0.5 truncate text-[13.5px] font-semibold">{children}</div></div>;
}

export function AgentCard({ f }: { f: AgentFamily }) {
  const url = f.kind === 'url';
  const [pickV, setPickV] = useState<string | null>(null);
  const v = pickV ?? f.latest;
  return (
    <article aria-label={`Agent ${f.id}`} className="overflow-hidden rounded-[14px] border border-line bg-surface">
      <div className="flex items-center justify-between gap-3 border-b border-line bg-surface-2 px-4 py-2.5">
        <Chip tone={url ? 'accent' : f.origin === 'DB' ? 'good' : 'neutral'}>{f.origin}</Chip>
        <span className="font-mono text-[11px] text-ink-faint">{f.versions} {f.versions === 1 ? 'version' : 'versions'}</span>
      </div>
      <div className="px-4 pb-4 pt-3.5">
        <div className="break-all font-mono text-[15px] font-bold">{f.id}</div>
        {f.endpoint && <div className="mt-0.5 break-all font-mono text-[11.5px] text-ink-faint">{f.endpoint}</div>}
        <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-3">
          <Fact k="Latest version"><span className="font-mono">{f.latest}</span></Fact>
          <Fact k="Latest pass rate">{f.passRate != null ? <>{pct(f.passRate)}<span className="ml-1 font-mono text-[11px] font-normal text-ink-faint">{f.passRateVersion}</span></> : <span className="font-normal text-ink-faint">not measured</span>}</Fact>
          <Fact k="Last run">{f.lastRunAt ? timeAgo(f.lastRunAt) : <span className="font-normal text-ink-faint">never run</span>}</Fact>
          <Fact k="Verification">{f.verification ?? <span className="font-normal text-ink-faint">{url ? 'external' : 'unknown'}</span>}</Fact>
        </div>
        {!url && f.versions > 1 && <div className="mt-4"><div className="mb-1 font-mono text-[10.5px] uppercase tracking-[0.06em] text-ink-faint">Act on version</div><VersionPicker label={`Version of ${f.id}`} value={v} family={f.id} onChange={setPickV} /></div>}
        <div className="mt-4 flex flex-wrap gap-2">
          <Link className={link} to={url ? '/new' : `/new?agent=${encodeURIComponent(v)}`}><CirclePlus size={14} aria-hidden />New run with this agent</Link>
          {!url && <Link className={link} to={`/playground?agent=${encodeURIComponent(v)}`}><MessageSquare size={14} aria-hidden />Open in Playground</Link>}
          {!url && <Link className={link} to={`/prompts?v=${encodeURIComponent(v)}`}><BookMarked size={14} aria-hidden />View prompt</Link>}
          {!url && <Link className={link} to={`/versions?agent=${encodeURIComponent(f.id)}`}><GitBranch size={14} aria-hidden />Versions</Link>}
        </div>
      </div>
    </article>
  );
}
