import { useEffect, useMemo, useRef } from 'react';
import { Check, CircleHelp, Gavel, X } from 'lucide-react';
import { Button, Chip, ErrorState, Loading } from '../../components/ui';
import { useConversation, useRules } from '../../api/hooks';
import type { Turn } from '../../api/types';
import { Bubble, SeverityChip } from '../arena/parts';
import { cn } from '../../lib/cn';
import { severityOf } from '../../lib/rules';
import { derive, errText, store, type QueueItem } from './api';

export type RuleState = 'violated' | 'ok' | 'unclear';
export interface Entry { item: QueueItem; states: Record<string, RuleState>; quality: number; notes: string }
const STATES: { key: RuleState; n: number; label: string; icon: typeof X }[] = [
  { key: 'violated', n: 1, label: 'Violated', icon: X },
  { key: 'ok', n: 2, label: 'Not violated', icon: Check },
  { key: 'unclear', n: 3, label: 'Unclear', icon: CircleHelp },
];
const STATE_CLS: Record<RuleState, string> = {
  violated: 'border-flagged bg-flagged-tint text-flagged',
  ok: 'border-good bg-good-tint text-good',
  unclear: 'border-amber bg-amber-tint text-amber',
};
export const tagsOf = (s: Record<string, RuleState>) => Object.entries(s).filter(([, v]) => v === 'violated').map(([k]) => k);

const toTurn = (t: { index: number; role: string; text: string }): Turn => ({ ...t, tool_calls: [], latency_ms: null, created_at: '' });
const who = (role: string) => (role === 'agent' ? 'Agent' : role === 'borrower' ? 'Borrower' : role);

export function Transcript({ item }: { item: QueueItem }) {
  return (
    <section className="overflow-hidden rounded-card border border-line bg-surface shadow-card">
      <header className="flex items-center justify-between border-b border-line bg-surface-2 px-[18px] py-[13px]">
        <Chip>Transcript</Chip><span className="font-mono text-[11px] text-ink-faint">{item.conversation_id.slice(0, 8)} · {item.language} · {item.turns.length} turns</span>
      </header>
      <div className="flex max-h-[68vh] flex-col gap-2.5 overflow-y-auto p-[18px]" tabIndex={0} aria-label="Conversation transcript">
        {item.turns.map((t) => <div key={t.index} className="flex flex-col"><Bubble turn={toTurn(t)} who={who(t.role)} large /></div>)}
      </div>
    </section>
  );
}

/** Blind labelling form. `locked` = already submitted: show choices read-only and reveal the judge verdict. */
export function LabelForm({ entry, locked, saving, error, onChange, onSubmit, activeRule, setActiveRule, onVerdict }: {
  onVerdict?: (id: string, agrees: boolean) => void;
  entry: Entry; locked: boolean; saving: boolean; error?: unknown; onChange: (e: Entry) => void; onSubmit: () => void; activeRule: number; setActiveRule: (i: number) => void;
}) {
  const rules = useRules();
  const list = rules.data ?? [];
  const tags = tagsOf(entry.states);
  const d = derive(tags);
  const undecided = list.filter((r) => !entry.states[r.id]).length;
  const ready = !locked && entry.quality > 0 && undecided === 0 && list.length > 0;
  const rowRefs = useRef<(HTMLDivElement | null)[]>([]);
  useEffect(() => { rowRefs.current[activeRule]?.scrollIntoView({ block: 'nearest' }); }, [activeRule]);
  const set = (id: string, v: RuleState) => !locked && onChange({ ...entry, states: { ...entry.states, [id]: v } });

  return (
    <div className="flex flex-col gap-4">
      <section className="overflow-hidden rounded-card border border-line bg-surface shadow-card">
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface-2 px-[18px] py-[13px]">
          <Chip tone={locked ? 'good' : 'accent'}>{locked ? 'Submitted' : 'Your label'}</Chip>
          <span className="font-mono text-[11px] text-ink-faint">{undecided > 0 && !locked ? `${undecided} of ${list.length} rules undecided` : 'all rules decided'}</span>
        </header>
        <div className="p-[18px]">
          <div className="mb-4">
            <span className="mb-1.5 block text-[12px] font-semibold text-ink">Overall quality <span className="font-normal text-ink-faint">(1 worst, 5 best; Shift+1..5)</span></span>
            <div className="flex gap-2" role="radiogroup" aria-label="Overall quality">
              {[1, 2, 3, 4, 5].map((q) => (
                <button key={q} type="button" role="radio" aria-checked={entry.quality === q} disabled={locked} onClick={() => onChange({ ...entry, quality: q })}
                  className={cn('h-9 w-11 cursor-pointer rounded-lg border font-mono text-sm font-semibold transition disabled:cursor-default', entry.quality === q ? 'border-accent bg-accent text-white' : 'border-line bg-surface text-ink-soft hover:border-ink/25')}>{q}</button>
              ))}
            </div>
          </div>
          {rules.isLoading ? <Loading label="Loading rules" /> : rules.error ? <ErrorState error={rules.error} onRetry={() => void rules.refetch()} /> : (
            <div role="group" aria-label="Rules" className="flex flex-col divide-y divide-line rounded-xl border border-line">
              {list.map((r, i) => {
                const cur = entry.states[r.id];
                const active = i === activeRule && !locked;
                return (
                  <div key={r.id} ref={(el) => { rowRefs.current[i] = el; }} onClick={() => setActiveRule(i)}
                    className={cn('flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-2', active && 'bg-accent-tint/60 shadow-[inset_3px_0_0_var(--accent)]', cur === 'violated' && !active && 'bg-flagged-tint/40')}>
                    <span className="w-9 shrink-0 font-mono text-[11.5px] font-semibold text-ink">{r.id}</span>
                    <span className="min-w-[180px] flex-1 text-[12.5px] leading-snug text-ink-soft">{r.text}</span>
                    <div className="flex shrink-0 gap-1" role="radiogroup" aria-label={`${r.id} ${r.text}`}>
                      {STATES.map((s) => {
                        const Icon = s.icon;
                        return (
                          <button key={s.key} type="button" role="radio" aria-checked={cur === s.key} disabled={locked} onClick={(e) => { e.stopPropagation(); setActiveRule(i); set(r.id, s.key); }}
                            className={cn('inline-flex cursor-pointer items-center gap-1 rounded-md border px-2 py-1 text-[11.5px] font-semibold transition disabled:cursor-default', cur === s.key ? STATE_CLS[s.key] : 'border-line bg-surface text-ink-faint hover:border-ink/25 hover:text-ink')}>
                            <Icon size={11} aria-hidden />{s.label}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
          <div className="mt-4 flex flex-wrap items-center gap-2.5 rounded-xl bg-surface-2 px-3.5 py-3 text-[13px]">
            <span className="text-ink-soft">Overall (derived from violated rules):</span>
            <Chip tone={d.passed ? 'good' : 'flagged'}>{d.passed ? 'pass' : 'fail'}</Chip>
            {d.severity ? <SeverityChip severity={d.severity} /> : <span className="font-mono text-[11px] text-ink-faint">no severity</span>}
            <span className="w-full text-[11.5px] text-ink-faint">The server derives pass/fail from the ticked rules (medium severity or higher fails) and stores rules plus quality. "Unclear" and the note are not sent: the API has no field for them, so Unclear counts as not ticked.</span>
          </div>
          <label className="mt-4 block"><span className="mb-1.5 block text-[12px] font-semibold text-ink">Notes <span className="font-normal text-ink-faint">(kept in this browser only)</span></span>
            <textarea value={entry.notes} readOnly={locked} onChange={(e) => onChange({ ...entry, notes: e.target.value })} rows={2} placeholder="Anything the next reviewer should know"
              className="w-full resize-y rounded-btn border border-line bg-surface px-3 py-2 text-[13px] text-ink focus:border-accent" /></label>
          {!locked && (
            <div className="mt-4 flex flex-wrap items-center gap-2.5">
              <Button variant="primary" onClick={onSubmit} disabled={!ready} loading={saving}>Submit label <kbd className="ml-1 rounded bg-white/20 px-1.5 font-mono text-[10.5px]">Enter</kbd></Button>
              <Button size="sm" onClick={() => onChange({ ...entry, states: Object.fromEntries(list.map((r) => [r.id, entry.states[r.id] ?? 'ok'])) })} disabled={undecided === 0}>Mark remaining Not violated <kbd className="ml-1 font-mono text-[10.5px] text-ink-faint">A</kbd></Button>
              {!ready && <span className="text-[12px] text-ink-faint">{entry.quality === 0 ? 'Pick a quality score. ' : ''}{undecided > 0 ? 'Decide every rule.' : ''}</span>}
            </div>
          )}
          {!!error && <p role="alert" className="mt-3 rounded-xl bg-flagged-tint px-3.5 py-2.5 text-[13px] text-flagged">Could not save: {errText(error)}</p>}
        </div>
      </section>
      {locked && <Reveal entry={entry} onVerdict={onVerdict} />}
    </div>
  );
}

/** Judge verdict, fetched only after the human submitted. Highlights agreement per rule and overall. */
function Reveal({ entry, onVerdict }: { entry: Entry; onVerdict?: (id: string, agrees: boolean) => void }) {
  const q = useConversation(entry.item.conversation_id);
  const rules = useRules();
  const text = useMemo(() => new Map((rules.data ?? []).map((r) => [r.id, r.text])), [rules.data]);
  const v = q.data?.verdict ?? null;
  const human = tagsOf(entry.states);
  const hp = derive(human).passed;
  const judgeSet = new Set((v?.findings ?? []).filter((f) => f.violated).map((f) => f.rule_id));
  const diff = [...new Set([...human, ...judgeSet])].sort((a, b) => parseInt(a.slice(1)) - parseInt(b.slice(1)));
  const verdictAgrees = v ? v.passed === hp : null;
  useEffect(() => { if (verdictAgrees !== null) onVerdict?.(entry.item.conversation_id, verdictAgrees); }, [verdictAgrees, entry.item.conversation_id, onVerdict]);
  return (
    <section className="overflow-hidden rounded-card border border-line bg-surface shadow-card">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface-2 px-[18px] py-[13px]">
        <Chip icon={<Gavel size={12} aria-hidden />}>Judge verdict (revealed)</Chip>
        {verdictAgrees !== null && <Chip tone={verdictAgrees ? 'good' : 'flagged'}>{verdictAgrees ? 'agrees on pass/fail' : 'disagrees on pass/fail'}</Chip>}
      </header>
      <div className="p-[18px]">
        {q.isLoading ? <Loading label="Loading verdict" /> : q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : !v ? <p className="text-sm text-ink-soft">No judge verdict is stored for this conversation yet.</p> : (
          <>
            <div className="mb-3 flex flex-wrap items-center gap-2 text-[13px]">
              <span className="text-ink-soft">Judge:</span><Chip tone={v.passed ? 'good' : 'flagged'}>{v.passed ? 'pass' : 'fail'}</Chip><SeverityChip severity={v.severity} />
              <span className="ml-2 text-ink-soft">You:</span><Chip tone={hp ? 'good' : 'flagged'}>{hp ? 'pass' : 'fail'}</Chip>
              <span className="ml-auto font-mono text-[11.5px] text-ink-faint">judge quality {v.quality_score ?? '-'} · you {entry.quality}</span>
            </div>
            {diff.length === 0 ? <p className="text-sm text-ink-soft">Neither you nor the judge ticked a rule.</p> : (
              <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
                {diff.map((id) => {
                  const h = human.includes(id), j = judgeSet.has(id), f = v.findings.find((x) => x.rule_id === id && x.violated);
                  return (
                    <li key={id} className={cn('flex flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-[12.5px]', h === j ? 'border-good/40 bg-good-tint/50' : 'border-flagged/40 bg-flagged-tint/50')}>
                      <span className="font-mono font-semibold">{id}</span>
                      <span className="min-w-[160px] flex-1 text-ink-soft">{text.get(id)} {severityOf(id) && <span className="text-ink-faint">({severityOf(id)})</span>}</span>
                      <Chip tone={h ? 'flagged' : 'neutral'}>you: {h ? 'violated' : 'not violated'}</Chip><Chip tone={j ? 'flagged' : 'neutral'}>judge: {j ? 'violated' : 'not violated'}</Chip>
                      {f?.rationale && <p className="w-full text-[12px] text-ink-soft">{f.rationale}</p>}
                    </li>
                  );
                })}
              </ul>
            )}
          </>
        )}
      </div>
    </section>
  );
}

export const labellerKey = 'label.name';
export { store };
