import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import { ClipboardCheck, Keyboard, ListPlus, UserRound } from 'lucide-react';
import { Button, Card, Chip, Empty, ErrorState, Loading, Stat, useToast } from '../../components/ui';
import { useRules } from '../../api/hooks';
import { ApiError } from '../../api/client';
import { Confirm } from '../settings/Confirm';
import { CalibrationPanel } from './CalibrationPanel';
import { LabelForm, Transcript, labellerKey, store, tagsOf, type Entry } from './LabelForm';
import { errText, useAgreement, useAssign, useProgress, useQueue, useSaveLabel } from './api';

const LEGEND: [string, string][] = [['Up / Down', 'move between rules'], ['1 / 2 / 3', 'Violated / Not violated / Unclear'], ['Shift+1..5', 'quality score'], ['A', 'mark the rest Not violated'], ['Enter', 'submit'], ['J / K', 'next / previous (after submit)']];

export function LabelView() {
  const [name, setName] = useState(() => store(labellerKey));
  const [draft, setDraft] = useState(name);
  const progress = useProgress(), agreement = useAgreement(), rules = useRules();
  const queue = useQueue(name);
  const save = useSaveLabel();
  const { toast } = useToast();
  const [history, setHistory] = useState<Entry[]>([]);
  const [review, setReview] = useState<number | null>(null); // index into history; null = the live queue item
  const [open, setOpen] = useState<Entry | null>(null);       // in-progress draft for the live item
  const [activeRule, setActiveRule] = useState(0);
  const [tally, setTally] = useState<Record<string, boolean>>({});
  const live = queue.data?.next ?? null;
  const nRules = rules.data?.length ?? 0;

  // a fresh draft whenever the live item changes
  useEffect(() => { setOpen(live ? { item: live, states: {}, quality: 0, notes: store(`label.note.${live.conversation_id}`) } : null); setActiveRule(0); }, [live?.conversation_id]); // eslint-disable-line react-hooks/exhaustive-deps

  const entry = review !== null ? history[review] : open;
  const locked = review !== null;
  const mine = progress.data?.[name];
  const onNote = (e: Entry) => { setOpen(e); store(`label.note.${e.item.conversation_id}`, e.notes); };

  const submit = useCallback(() => {
    if (!open || locked || !name || !rules.data || open.quality < 1 || rules.data.some((r) => !open.states[r.id]) || save.isPending) return;
    save.mutate({ conversation_id: open.item.conversation_id, labeller: name, quality: open.quality, failure_tags: tagsOf(open.states) }, {
      onSuccess: () => { setHistory((h) => { setReview(h.length); return [...h, open]; }); toast('Label saved. Judge verdict revealed below.'); },
    });
  }, [open, locked, name, rules.data, save, toast]);

  const keys = useRef({ submit, entry, locked, nRules, history, review, open });
  keys.current = { submit, entry, locked, nRules, history, review, open };
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return;
      if (document.querySelector('[role="dialog"][aria-modal="true"]')) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const k = keys.current;
      const rs = rules.data ?? [];
      const nav = (dir: 1 | -1) => {
        if (k.review === null) { if (dir === -1 && k.history.length) setReview(k.history.length - 1); return; }
        const n = k.review + dir;
        if (n < 0) return;
        setReview(n >= k.history.length ? null : n);
      };
      if (e.key === 'j' || e.key === 'J') { nav(1); return; }
      if (e.key === 'k' || e.key === 'K') { nav(-1); return; }
      if (k.locked) { if (e.key === 'Enter') nav(1); return; }
      if (!k.open) return;
      if (e.key === 'Enter') { e.preventDefault(); k.submit(); return; }
      if (e.key === 'ArrowDown') { e.preventDefault(); setActiveRule((i) => Math.min(i + 1, k.nRules - 1)); return; }
      if (e.key === 'ArrowUp') { e.preventDefault(); setActiveRule((i) => Math.max(i - 1, 0)); return; }
      if (e.shiftKey && /^Digit[1-5]$/.test(e.code)) { setOpen((o) => o && { ...o, quality: Number(e.code.slice(5)) }); return; }
      if (e.key === 'a' || e.key === 'A') { setOpen((o) => o && { ...o, states: Object.fromEntries(rs.map((r) => [r.id, o.states[r.id] ?? 'ok'])) }); return; }
      if (['1', '2', '3'].includes(e.key) && !e.shiftKey) {
        const r = rs[activeRuleRef.current]; if (!r) return;
        const v = (['violated', 'ok', 'unclear'] as const)[Number(e.key) - 1];
        setOpen((o) => o && { ...o, states: { ...o.states, [r.id]: v } });
        setActiveRule((i) => Math.min(i + 1, k.nRules - 1));
      }
    };
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, [rules.data]);
  const activeRuleRef = useRef(0);
  activeRuleRef.current = activeRule;

  const onVerdict = useCallback((id: string, ok: boolean) => setTally((t) => (t[id] === ok ? t : { ...t, [id]: ok })), []);
  const tv = Object.values(tally), agreeN = tv.filter(Boolean).length;
  const ag = agreement.data;

  return (
    <div className="rise space-y-5">
      <div className="rise-item flex flex-wrap items-center gap-3 rounded-card border border-line bg-surface px-[18px] py-3 shadow-card">
        <UserRound size={16} className="text-ink-faint" aria-hidden />
        <label className="flex items-center gap-2 text-[13px] font-semibold text-ink" htmlFor="labeller">Labeller</label>
        <input id="labeller" list="labellers" value={draft} onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') { setName(draft.trim()); store(labellerKey, draft.trim()); setHistory([]); setReview(null); } }}
          placeholder="Your name" className="w-48 rounded-btn border border-line bg-surface px-3 py-1.5 text-[13px] focus:border-accent" />
        <datalist id="labellers">{Object.keys(progress.data ?? {}).map((n) => <option key={n} value={n} />)}</datalist>
        <Button size="sm" variant="primary" disabled={!draft.trim() || draft.trim() === name} onClick={() => { setName(draft.trim()); store(labellerKey, draft.trim()); setHistory([]); setReview(null); }}>Start labelling</Button>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {name && mine && <Stat value={`${mine.done}/${mine.total}`} label="labelled by you" className="py-1.5" />}
          {ag && ag.n_shared > 0 && <Chip title="Conversations every labeller sees, used for kappa">{ag.n_shared} double-labelled</Chip>}
          {mine && mine.total > 0 && <Chip tone="accent">{queue.data?.remaining ?? mine.total - mine.done} left</Chip>}
        </div>
      </div>

      <div className="rise-item grid items-start gap-5 [grid-template-columns:minmax(0,5fr)_minmax(0,6fr)] max-[1100px]:grid-cols-1">
        <div className="min-w-0 space-y-4 min-[1101px]:sticky min-[1101px]:top-4">
          {!name ? <Card><Empty compact icon={<UserRound size={20} />} title="Enter your name to start">Your queue is kept per labeller. The name is saved in this browser.</Empty></Card>
            : queue.isLoading ? <Card><Loading label="Loading your queue" /></Card>
            : queue.error ? <Card><ErrorState error={queue.error} onRetry={() => void queue.refetch()} /></Card>
            : entry ? <Transcript item={entry.item} />
            : <Card><Empty icon={<ClipboardCheck size={20} />} title={mine ? 'Your queue is empty' : 'Nothing is assigned to you'}>
                {mine ? 'Every conversation assigned to you is labelled. Thank you.' : `No conversations are assigned to "${name}". Use "Seed the queue" below to assign unlabelled conversations, or pick a name from the suggestions.`}
              </Empty></Card>}
        </div>
        <div className="min-w-0">
          {entry ? <LabelForm entry={entry} locked={locked} saving={save.isPending} error={save.error} onChange={onNote} onSubmit={submit} activeRule={activeRule} setActiveRule={setActiveRule} onVerdict={onVerdict} />
            : <Card tag="Your label" label="blind: no judge output shown"><p className="text-sm text-ink-soft">The form appears here once a conversation is loaded. The judge verdict stays hidden until you submit.</p></Card>}
          {locked && review !== null && (
            <div className="mt-4 flex justify-end"><Button variant="primary" onClick={() => setReview(review + 1 >= history.length ? null : review + 1)}>{review + 1 >= history.length ? (live ? 'Next conversation' : 'Back to queue') : 'Next'} <kbd className="ml-1 rounded bg-white/20 px-1.5 font-mono text-[10.5px]">J</kbd></Button></div>
          )}
          <div className="mt-4">
            <Card tag="Shortcuts" tagTone="neutral" label={<span className="inline-flex items-center gap-1"><Keyboard size={12} aria-hidden />keyboard</span>}>
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-[12.5px]">
                {LEGEND.map(([k, d]) => <Fragment key={k}><dt><kbd className="rounded border border-line bg-surface-2 px-1.5 py-0.5 font-mono text-[11px]">{k}</kbd></dt><dd className="m-0 text-ink-soft">{d}</dd></Fragment>)}
              </dl>
              {history.length > 0 && <p className="mt-3 text-[12px] text-ink-faint">This session: {history.length} labelled{review !== null ? `, viewing #${review + 1}` : ''}. J/K steps through them; submitted labels are read-only.</p>}
            </Card>
          </div>
        </div>
      </div>

      <div className="rise-item grid items-stretch gap-5 grid-cols-2 max-[1100px]:grid-cols-1">
        <Card tag="Agreement" label="labellers and judge" className="h-full">
          <div className="mb-3 flex flex-wrap gap-3">
            <Stat value={ag?.fleiss_kappa_passed != null ? ag.fleiss_kappa_passed.toFixed(2) : '-'} label="Fleiss kappa (pass/fail)" tone={ag?.fleiss_kappa_passed != null ? (ag.fleiss_kappa_passed >= 0.7 ? 'good' : 'bad') : undefined} />
            <Stat value={ag?.mean_abs_quality_diff != null ? ag.mean_abs_quality_diff.toFixed(2) : '-'} label="mean quality gap" />
          </div>
          {agreement.error ? <ErrorState error={agreement.error} onRetry={() => void agreement.refetch()} /> : ag && !ag.complete ? (
            <p className="mb-3 rounded-xl bg-surface-2 px-3.5 py-3 text-[13px] text-ink-soft">{ag.n_shared === 0 ? 'No shared (double-labelled) items are assigned, so labeller agreement cannot be measured. Seed the queue with a shared overlap and at least two labellers.' : `Available once every labeller finishes the shared items: ${ag.n_shared_complete} of ${ag.n_shared} complete.`}</p>
          ) : ag && Object.keys(ag.pairwise_cohen).length > 0 ? (
            <div className="mb-3 flex flex-wrap gap-1.5">{Object.entries(ag.pairwise_cohen).map(([k, v]) => <Chip key={k}>{k.replace('|', ' vs ')}: {v.toFixed(2)}</Chip>)}</div>
          ) : null}
          <div className="rounded-xl border border-line px-3.5 py-3 text-[13px]">
            <b>Judge vs you.</b>{' '}
            {tv.length === 0 ? <span className="text-ink-soft">Appears after you submit a label: the judge's pass/fail is compared with yours. The full measurement is the calibration run.</span>
              : <span className="text-ink-soft">This session the judge matched your pass/fail on <b className="font-mono text-ink">{agreeN}</b> of <b className="font-mono text-ink">{tv.length}</b> conversations ({Math.round((100 * agreeN) / tv.length)}%).</span>}
          </div>
        </Card>
        <div id="calibration" className="scroll-mt-4"><CalibrationPanel /></div>
      </div>

      <Seed knownNames={Object.keys(progress.data ?? {})} me={name} />
    </div>
  );
}

function Seed({ knownNames, me }: { knownNames: string[]; me: string }) {
  const assign = useAssign();
  const { toast } = useToast();
  const [shared, setShared] = useState(0);
  const [who, setWho] = useState('');
  const [ask, setAsk] = useState(false);
  const [force, setForce] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const names = (who || me).split(',').map((s) => s.trim()).filter(Boolean);
  const go = () => assign.mutate({ labellers: names, n_shared: shared, force }, {
    onSuccess: (r) => { setAsk(false); setErr(null); toast(`Assigned: ${Object.entries(r.by_labeller).map(([k, v]) => `${k} ${v}`).join(', ')}`); },
    onError: (e) => { setAsk(false); setErr(errText(e)); if (e instanceof ApiError && e.code === 'ASSIGNMENT_LOCKED') setForce(false); },
  });
  return (
    <Card tag="Seed the queue" label="POST /labels/assign">
      <p className="mb-3 max-w-[70ch] text-[13px] text-ink-soft">Assigns every unlabelled conversation to the labellers below. The number is how many of them <b>everyone</b> labels (the double-labelled overlap used for kappa); the rest are dealt out evenly. {knownNames.length > 0 && <>Already assigned: <span className="font-mono">{knownNames.join(', ')}</span>.</>}</p>
      <div className="flex flex-wrap items-end gap-3">
        <label className="block"><span className="mb-1 block text-[12px] font-semibold">Labellers (comma separated)</span>
          <input value={who} onChange={(e) => setWho(e.target.value)} placeholder={me || 'Name1, Name2'} className="w-64 rounded-btn border border-line bg-surface px-3 py-2 text-[13px] focus:border-accent" /></label>
        <label className="block"><span className="mb-1 block text-[12px] font-semibold">Shared by everyone</span>
          <input type="number" min={0} value={shared} onChange={(e) => setShared(Math.max(0, Number(e.target.value) || 0))} className="w-28 rounded-btn border border-line bg-surface px-3 py-2 font-mono text-[13px] focus:border-accent" /></label>
        <Button icon={<ListPlus size={14} />} disabled={names.length === 0} onClick={() => setAsk(true)}>Assign {shared > 0 ? `${shared} shared + ` : ''}unlabelled conversations</Button>
      </div>
      {err && <div role="alert" className="mt-3 rounded-xl bg-flagged-tint px-3.5 py-2.5 text-[13px] text-flagged">{err}
        {err.includes('ASSIGNMENT_LOCKED') && <label className="mt-1.5 flex items-center gap-2 text-ink"><input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />Override anyway (reshuffles every queue and restarts agreement)</label>}</div>}
      <Confirm open={ask} onClose={() => setAsk(false)} onConfirm={go} loading={assign.isPending} title="Assign conversations" confirmLabel="Assign">
        <p>Assign all unlabelled conversations to <b className="text-ink">{names.join(', ')}</b>{shared > 0 ? `, with ${shared} labelled by everyone` : ''}. This replaces any earlier assignment{force ? ' (forced)' : ''}. No LLM calls are made.</p>
      </Confirm>
    </Card>
  );
}
