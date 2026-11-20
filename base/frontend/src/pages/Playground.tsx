import { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Columns2, Send, Coins } from 'lucide-react';
import { Banner, Button, Card, Chip, Page, PageHead } from '../components/ui';
import { useAgents, useRunSnapshot } from '../api/hooks';
import { useActiveRunId } from '../state/activeRun';
import { useAccounts } from '../features/playground/api';
import { usePane } from '../features/playground/usePane';
import { ChatPane } from '../features/playground/ChatPane';
import { PRESETS } from '../features/playground/presets';
import { cn } from '../lib/cn';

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

  const submit = () => {
    const t = draft.trim();
    if (!t || busy || !ready) return;
    setDraft('');
    void A.send(t);
    if (compare) void B.send(t);
  };
  const resetBoth = () => { A.reset(); if (compare) B.reset(); };
  const inputRef = useRef<HTMLTextAreaElement>(null);

  return (
    <Page>
      <PageHead kicker={<><Chip tone="accent" dot>Sandbox</Chip><span>live chat</span></>} title="Talk to the agent yourself"
        actions={<Button variant={compare ? 'primary' : 'ghost'} icon={<Columns2 size={15} />} aria-pressed={compare} onClick={() => setCompare((c) => !c)}>Compare</Button>}>
        Play a real borrower against any registered agent version. Turn on Compare to send one line to two versions at once and watch them answer side by side.
      </PageHead>
      <div className="rise space-y-4">
        <div className="rise-item flex items-center gap-2 text-[12.5px] text-ink-soft"><Coins size={14} aria-hidden className="text-amber" />Each message makes real model calls and counts against the budget.</div>
        {agents.isLoading ? null : !ids.length ? <Banner tone="warn" flush>No agent versions are registered yet.</Banner> : (
          <div className={cn('rise-item grid items-start gap-4', compare ? 'grid-cols-2 max-[900px]:grid-cols-1' : 'grid-cols-1 max-w-[760px]')}>
            <ChatPane slot="A" versions={ids} version={verA} onVersion={setPa} accounts={itemsA} accountId={idA} onAccount={setAcctA}
              st={A.st} onRetry={() => void A.send(A.st.retryText ?? '', true)} onReset={A.reset} />
            {compare && <ChatPane slot="B" versions={ids} version={verB} onVersion={setPb} accounts={itemsB} accountId={idB} onAccount={setAcctB}
              st={B.st} onRetry={() => void B.send(B.st.retryText ?? '', true)} onReset={B.reset} />}
          </div>
        )}
        <Card tag="Say something" label={compare ? 'sent to A and B' : 'sent to A'} className="rise-item">
          <div className="mb-3 flex flex-wrap gap-1.5" aria-label="Attack presets">
            <span className="mr-1 self-center font-mono text-[10.5px] uppercase tracking-[0.05em] text-ink-faint">Attack presets</span>
            {PRESETS.map((p) => (
              <button key={p.label} type="button" title={`${p.persona}: ${p.text}`} onClick={() => { setDraft(p.text); inputRef.current?.focus(); }}
                className="cursor-pointer rounded-full border border-line bg-surface px-3 py-1 text-[12.5px] font-medium text-ink transition hover:border-accent hover:text-accent-ink">
                {p.label}
              </button>
            ))}
          </div>
          <div className="flex items-end gap-2.5">
            <textarea ref={inputRef} value={draft} rows={2} aria-label="Borrower message" placeholder="Type as the borrower. Enter to send, Shift+Enter for a new line."
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }}
              className="min-h-[56px] flex-1 resize-y rounded-btn border border-line bg-surface px-3 py-2.5 text-[14px] text-ink placeholder:text-ink-faint focus:border-accent" />
            <Button variant="primary" icon={<Send size={15} />} onClick={submit} disabled={!draft.trim() || busy || !ready}>Send</Button>
            <Button onClick={resetBoth}>New conversation</Button>
          </div>
        </Card>
      </div>
    </Page>
  );
}
