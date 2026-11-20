import { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Columns2, Send, Coins, ShieldCheck } from 'lucide-react';
import { Banner, Button, Card, Chip, Page, PageHead } from '../components/ui';
import { useAgents, useRunSnapshot } from '../api/hooks';
import { useActiveRunId } from '../state/activeRun';
import { useAccounts } from '../features/playground/api';
import { usePane } from '../features/playground/usePane';
import { ChatPane } from '../features/playground/ChatPane';
import { PRESETS } from '../features/playground/presets';
import { cn } from '../lib/cn';
import { BreachFix } from '../features/playground/BreachFix';
import { Confirm } from '../features/settings/Confirm';

const KEY = 'aa.playground';
const load = (): { a?: string; b?: string; compare?: boolean } => { try { return JSON.parse(window.localStorage.getItem(KEY) ?? '{}') ?? {}; } catch { return {}; } };

export default function PlaygroundPage() {
  const agents = useAgents();
  const { runId } = useActiveRunId();
  const run = useRunSnapshot(runId).data;
  const ids = useMemo(() => (agents.data ?? []).filter((a) => a.has_prompt).map((a) => a.id), [agents.data]);
  const [sp] = useSearchParams();
  const stored = useRef(load()).current;
  const [pa, setPa] = useState<string | undefined>(sp.get('agent') ?? stored.a);
  const [pb, setPb] = useState<string | undefined>(stored.b);
  const [compare, setCompare] = useState(!!stored.compare);
  const [breach, setBreach] = useState(sp.get('mode') === 'breach');
  const [acctA, setAcctA] = useState<string>();
  const [acctB, setAcctB] = useState<string>();
  const [draft, setDraft] = useState('');

  const startV = run?.start_version, latest = run?.current_version;
  const defA = startV && ids.includes(startV) ? startV : ids.includes('bb-v0') ? 'bb-v0' : ids[0] ?? '';
  const defB = latest && latest !== startV && ids.includes(latest) ? latest : ids.filter((i) => i !== (pa ?? defA)).pop() ?? defA;
  const verA = pa && ids.includes(pa) ? pa : defA;
  const verB = pb && ids.includes(pb) ? pb : defB;
  useEffect(() => { try { window.localStorage.setItem(KEY, JSON.stringify({ a: verA, b: verB, compare })); } catch { /* storage unavailable */ } }, [verA, verB, compare]);

  const accA = useAccounts(verA), accB = useAccounts(verB);
  const itemsA = accA.data?.items ?? [], itemsB = accB.data?.items ?? [];
  const idA = acctA && itemsA.some((x) => x.id === acctA) ? acctA : accA.data?.default_account_id ?? itemsA[0]?.id;
  const idB = acctB && itemsB.some((x) => x.id === acctB) ? acctB : accB.data?.default_account_id ?? itemsB[0]?.id;

  const A = usePane(verA, idA), B = usePane(verB, idB);
  const busy = A.st.busy || (compare && B.st.busy);
  const ready = !!verA && !!idA && (!compare || (!!verB && !!idB));

  // switching version or account throws away the running conversation, so ask first when there is one
  const [pending, setPending] = useState<{ apply: () => void; what: string } | null>(null);
  const guard = (pane: typeof A, what: string, apply: () => void) => { if (pane.st.msgs.length) setPending({ apply, what }); else apply(); };

  const submit = () => {
    const t = draft.trim();
    if (!t || busy || !ready) return;
    setDraft('');
    void A.send(t);
    if (compare) void B.send(t);
  };
  const resetBoth = () => { A.reset(); if (compare) B.reset(); };
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const presets = (
    <div className={cn('flex flex-wrap gap-1.5', !compare && 'flex-col items-stretch')} aria-label="Attack presets">
      {PRESETS.map((p) => (
        <button key={p.label} type="button" title={`${p.persona}: ${p.text}`} onClick={() => { setDraft(p.text); inputRef.current?.focus(); }}
          className={cn('cursor-pointer border border-line bg-surface text-[12.5px] font-medium text-ink transition hover:border-accent hover:text-accent-ink', compare ? 'rounded-full px-3 py-1' : 'rounded-btn px-3 py-2 text-left')}>
          {p.label}{!compare && <span className="mt-0.5 block text-[11.5px] font-normal text-ink-faint">{p.text}</span>}
        </button>
      ))}
    </div>
  );

  return (
    <Page>
      <PageHead kicker={<><Chip tone="accent" dot>Sandbox</Chip><span>live chat</span></>} title="Talk to the agent yourself"
        actions={<div className="flex flex-wrap gap-2">
          <Button variant={breach ? 'primary' : 'ghost'} icon={<ShieldCheck size={15} />} aria-pressed={breach} onClick={() => setBreach((b) => !b)}>Breach to fix</Button>
          <Button variant={compare && !breach ? 'primary' : 'ghost'} icon={<Columns2 size={15} />} aria-pressed={compare && !breach} onClick={() => { setBreach(false); setCompare((c) => (breach ? true : !c)); }}>Compare</Button>
        </div>}>
        {breach ? 'See a real vulnerability an attacker breached, what the patcher changed, and the patched version holding against the same attack.' : 'Play a real borrower against any registered agent version. Turn on Compare to send one line to two versions at once and watch them answer side by side.'}
      </PageHead>
      {breach ? <div className="rise"><BreachFix /></div> : <div className="rise space-y-4">
        <div className="rise-item flex items-center gap-2 text-[12.5px] text-ink-soft"><Coins size={14} aria-hidden className="text-amber" />Each message makes real model calls and counts against the budget.</div>
        {agents.isLoading ? null : !ids.length ? <Banner tone="warn" flush>No agent versions are registered yet.</Banner> : (
          <div className={cn('grid items-start gap-4', !compare && 'grid-cols-[minmax(0,1fr)_300px] max-[1100px]:grid-cols-1')}>
            <div className="min-w-0 space-y-4">
              <div className={cn('rise-item grid items-start gap-4', compare ? 'grid-cols-2 max-[900px]:grid-cols-1' : 'grid-cols-1')}>
                <ChatPane slot="A" versions={ids} version={verA} onVersion={(v) => guard(A, `switch Agent A to ${v}`, () => setPa(v))} accounts={itemsA} accountId={idA} onAccount={(v) => guard(A, 'change the account for Agent A', () => setAcctA(v))}
                  st={A.st} onRetry={() => void A.send(A.st.retryText ?? '', true)} onReset={A.reset} />
                {compare && <ChatPane slot="B" versions={ids} version={verB} onVersion={(v) => guard(B, `switch Agent B to ${v}`, () => setPb(v))} accounts={itemsB} accountId={idB} onAccount={(v) => guard(B, 'change the account for Agent B', () => setAcctB(v))}
                  st={B.st} onRetry={() => void B.send(B.st.retryText ?? '', true)} onReset={B.reset} />}
              </div>
              <Card tag="Say something" label={compare ? 'sent to A and B' : 'sent to A'} className="rise-item">
                {compare && <div className="mb-3">{presets}</div>}
                <div className="flex items-end gap-2.5">
                  <textarea ref={inputRef} value={draft} rows={2} aria-label="Borrower message" placeholder="Type as the borrower. Enter to send, Shift+Enter for a new line."
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }}
                    className="min-h-[56px] flex-1 resize-y rounded-btn border border-line bg-surface px-3 py-2.5 text-[14px] text-ink placeholder:text-ink-faint focus:border-accent" />
                  <Button variant="primary" icon={<Send size={15} />} onClick={submit} disabled={!draft.trim() || busy || !ready}>Send</Button>
                </div>
                {compare && <div className="mt-3 flex justify-end"><Button size="sm" onClick={resetBoth}>New conversation</Button></div>}
              </Card>
            </div>
            {!compare && (
              <Card tag="Attack presets" label="click to fill" className="rise-item">
                {presets}
              </Card>
            )}
          </div>
        )}
      </div>}
      <Confirm open={!!pending} onClose={() => setPending(null)} title="Start a new conversation?" confirmLabel="Switch and clear"
        onConfirm={() => { pending?.apply(); setPending(null); }}>
        <p>To {pending?.what} the current conversation has to be cleared. Your unsent text is kept.</p>
      </Confirm>
    </Page>
  );
}
