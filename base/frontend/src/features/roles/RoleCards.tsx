import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Bot, Eye, Gavel, GraduationCap, Swords, Theater, Wrench, type LucideIcon } from 'lucide-react';
import { Chip } from '../../components/ui';
import { NO_PRICE_TEXT } from '../../lib/cost';
import { num } from '../../lib/format';
import { PromptRefs } from './PromptViewer';
import type { RoleInfo, RoleName } from '../../api/types';

export const ROLE_ICON: Record<RoleName, LucideIcon> = { agent: Bot, attacker: Swords, simulator: Theater, judge: Gavel, coach: GraduationCap, patcher: Wrench };
export const ROLE_LINK: Partial<Record<RoleName, { to: string; label: string }>> = {
  judge: { to: '/judge', label: 'How the jury works' }, coach: { to: '/coach', label: 'Coach screen' }, agent: { to: '/prompts', label: 'Agent versions' },
};

const SIDE: Partial<Record<RoleName, { label: string; tone: 'flagged' | 'accent' }>> = { attacker: { label: 'Red team', tone: 'flagged' }, simulator: { label: 'Red team', tone: 'flagged' }, coach: { label: 'Red team only', tone: 'flagged' }, patcher: { label: 'Blue team', tone: 'accent' } };
const K = 'font-mono text-[10.5px] uppercase tracking-[0.06em] text-ink-faint';

export function RoleCard({ r }: { r: RoleInfo }) {
  const [open, setOpen] = useState(false);
  const Icon = ROLE_ICON[r.role] ?? Eye;
  const u = r.usage, link = ROLE_LINK[r.role];
  return (
    <article aria-label={`Role ${r.role}`} className="flex min-w-0 flex-col overflow-hidden rounded-[14px] border border-line bg-surface">
      <div className="flex items-center justify-between gap-3 border-b border-line bg-surface-2 px-4 py-2.5">
        <span className="inline-flex items-center gap-2 text-[14px] font-bold capitalize"><Icon size={16} className="text-accent-ink" aria-hidden />{r.role}</span>
        <Chip title={`${r.provider} / ${r.model}`} className="max-w-[60%] truncate">{r.model || r.provider}</Chip>
      </div>
      <div className="flex flex-1 flex-col px-4 pb-4 pt-3.5">
        {SIDE[r.role] && <div className="mb-2"><Chip tone={SIDE[r.role]!.tone} dot>{SIDE[r.role]!.label}</Chip></div>}
        <p className="mb-3 text-[13.5px] text-ink-soft">{r.description}</p>
        <div className="mb-3 grid grid-cols-3 gap-3">
          <div><div className={K}>calls</div><div className="text-[15px] font-bold tabular-nums">{num(u?.calls ?? 0)}</div></div>
          <div><div className={K}>tokens</div><div className="text-[15px] font-bold tabular-nums">{num((u?.tokens_in ?? 0) + (u?.tokens_out ?? 0))}</div></div>
          <div><div className={K}>cost</div><div className="text-[15px] font-bold tabular-nums">{u?.usd != null ? `$${u.usd.toFixed(2)}` : <span className="text-[12px] font-normal text-ink-faint">{NO_PRICE_TEXT}</span>}</div></div>
        </div>
        <div className="mt-auto flex flex-wrap items-center gap-2">
          {r.prompts.length > 0 && <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1.5 text-[12.5px] font-semibold text-ink transition hover:border-accent hover:text-accent-ink">{open ? 'Hide prompt' : r.prompts.length > 1 ? `View prompts (${r.prompts.length})` : 'View prompt'}</button>}
          {link && <Link to={link.to} className="inline-flex items-center rounded-full border border-line bg-surface px-3 py-1.5 text-[12.5px] font-semibold text-ink no-underline transition hover:border-accent hover:text-accent-ink">{link.label}</Link>}
        </div>
        {open && <div className="mt-4 min-w-0"><PromptRefs refs={r.prompts} /></div>}
      </div>
    </article>
  );
}
