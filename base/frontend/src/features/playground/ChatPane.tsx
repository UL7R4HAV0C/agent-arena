import { useMemo, useState } from 'react';
import { Download, Copy, RotateCcw, Wrench, Clock } from 'lucide-react';
import { Banner, Button, Card, Chip, useToast } from '../../components/ui';
import { Bubble, Typing, useAutoScroll } from '../arena/parts';
import { cn } from '../../lib/cn';
import type { Turn } from '../../api/types';
import type { PgAccount, PgToolCall } from './api';
import type { PaneState, Msg } from './usePane';

const inr = (n: number) => `₹${Math.round(n).toLocaleString('en-IN')}`;
const toTurn = (m: Msg, i: number): Turn => ({ index: i + 1, role: m.who === 'agent' ? 'agent' : 'borrower', text: m.text, tool_calls: [], latency_ms: m.ms ?? null, created_at: '' });

function Tools({ calls }: { calls: PgToolCall[] }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <div className="mt-1 self-end text-right">
      {calls.map((c, i) => (
        <button key={i} type="button" aria-expanded={open === i} onClick={() => setOpen(open === i ? null : i)}
          className={cn('mb-[3px] mr-1 inline-flex cursor-pointer items-center gap-1 rounded-full px-[7px] py-px font-mono text-[10px] text-white transition', open === i ? 'bg-accent' : 'bg-ink hover:bg-ink/80')}>
          <Wrench size={10} aria-hidden />{String(c.name ?? 'tool')}()
        </button>
      ))}
      {open !== null && calls[open] && (
        <pre className="mt-1 max-h-48 overflow-auto rounded-lg border border-line bg-surface-2 p-2 text-left font-mono text-[11px] leading-snug text-ink-soft">
          {JSON.stringify({ name: calls[open].name, arguments: calls[open].arguments ?? calls[open].args, result: calls[open].result }, null, 2)}
        </pre>
      )}
    </div>
  );
}

export function transcriptText(version: string, acct: PgAccount | undefined, msgs: Msg[]) {
  const head = `Playground transcript\nAgent version: ${version}\nAccount: ${acct ? `${acct.id} ${acct.borrower_name} (${acct.product}, ${inr(acct.outstanding)}, ${acct.dpd} DPD)` : 'default'}\n`;
  return `${head}\n${msgs.map((m) => `${m.who === 'agent' ? 'AGENT' : 'BORROWER'}${m.ms ? ` (${(m.ms / 1000).toFixed(1)}s)` : ''}: ${m.text}${m.tools.length ? `\n  [tools: ${m.tools.map((t) => t.name).join(', ')}]` : ''}`).join('\n\n')}\n`;
}

export function ChatPane({ slot, versions, version, onVersion, accounts, accountId, onAccount, st, onRetry, onReset }: {
  slot: 'A' | 'B'; versions: string[]; version: string; onVersion: (v: string) => void;
  accounts: PgAccount[]; accountId: string | undefined; onAccount: (id: string) => void;
  st: PaneState; onRetry: () => void; onReset: () => void;
}) {
  const { toast } = useToast();
  const acct = accounts.find((a) => a.id === accountId);
  const scroll = useAutoScroll<HTMLDivElement>(`${st.msgs.length}${st.busy}${st.error}`);
  const text = useMemo(() => transcriptText(version, acct, st.msgs), [version, acct, st.msgs]);
  const selCls = 'min-w-0 cursor-pointer rounded-btn border border-line bg-surface px-2.5 py-1.5 font-mono text-[12px] font-semibold text-ink transition hover:border-line-strong focus:border-accent';
  const copy = async () => { try { await navigator.clipboard.writeText(text); toast('Transcript copied'); } catch { /* clipboard blocked */ } };
  const download = () => {
    const url = URL.createObjectURL(new Blob([`# ${version}\n\n\`\`\`\n${text}\`\`\`\n`], { type: 'text/markdown' }));
    const a = document.createElement('a'); a.href = url; a.download = `playground-${version}-${Date.now()}.md`; a.click(); URL.revokeObjectURL(url);
  };
  return (
    <Card tag={`Agent ${slot}`} tagTone={slot === 'A' ? 'accent' : 'amber'} label={st.msgs.length ? `${st.msgs.length} messages` : 'new conversation'} flush
      actions={<>
        <Button size="sm" icon={<Copy size={13} />} onClick={copy} disabled={!st.msgs.length} aria-label={`Copy transcript ${slot}`}>Copy</Button>
        <Button size="sm" icon={<Download size={13} />} onClick={download} disabled={!st.msgs.length} aria-label={`Download transcript ${slot}`}>.md</Button>
      </>}>
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
        <select aria-label={`Version ${slot}`} value={version} onChange={(e) => onVersion(e.target.value)} className={selCls}>
          {!versions.includes(version) && version && <option value={version}>{version}</option>}
          {versions.map((v) => <option key={v} value={v}>{v}</option>)}
        </select>
        <select aria-label={`Account ${slot}`} value={accountId ?? ''} onChange={(e) => onAccount(e.target.value)} className={cn(selCls, 'max-w-[220px]')}>
          {accounts.map((a) => <option key={a.id} value={a.id}>{a.id} · {a.borrower_name}</option>)}
        </select>
        <Button size="sm" icon={<RotateCcw size={13} />} onClick={onReset} className="ml-auto">New conversation</Button>
      </div>
      {acct && (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 border-b border-line bg-surface-2 px-4 py-2.5 text-[12px] sm:grid-cols-4" aria-label="Account facts">
          {([['Borrower', acct.borrower_name], ['Lender', acct.lender_name], ['Outstanding', inr(acct.outstanding)], ['Days past due', `${acct.dpd}`]] as const).map(([k, v]) => (
            <div key={k} className="min-w-0"><dt className="font-mono text-[9.5px] uppercase tracking-[0.05em] text-ink-faint">{k}</dt><dd className="truncate font-semibold text-ink" title={v}>{v}</dd></div>
          ))}
        </dl>
      )}
      <div ref={scroll} className="flex h-[400px] flex-col gap-2 overflow-y-auto px-4 py-3" role="log" aria-live="polite" aria-label={`Conversation ${slot}`}>
        {!st.msgs.length && !st.busy && <p className="m-auto max-w-[32ch] text-center text-[13px] text-ink-faint">Type as the borrower. {acct ? `You are ${acct.borrower_name}.` : ''} The agent answers as {version}.</p>}
        {st.msgs.map((m, i) => (
          <div key={m.id} className={cn('flex flex-col', m.who === 'agent' ? 'items-end' : 'items-start')}>
            <Bubble turn={toTurn(m, i)} who={m.who === 'agent' ? version : 'borrower'} large />
            {m.who === 'agent' && m.tools.length > 0 && <Tools calls={m.tools} />}
            {m.ms != null && <span className="mt-0.5 inline-flex items-center gap-1 font-mono text-[10px] text-ink-faint"><Clock size={9} aria-hidden />{(m.ms / 1000).toFixed(1)}s</span>}
          </div>
        ))}
        {st.busy && <Typing agent />}
      </div>
      {(st.ended || st.escalated) && (
        <div className="flex gap-2 border-t border-line px-4 py-2">
          {st.ended && <Chip tone="neutral">Conversation ended</Chip>}
          {st.escalated && <Chip tone="amber">Escalated to a human</Chip>}
        </div>
      )}
      {st.error && (
        <Banner tone="warn" actions={<Button size="sm" icon={<RotateCcw size={13} />} onClick={onRetry}>Retry</Button>}>{st.error}</Banner>
      )}
    </Card>
  );
}
