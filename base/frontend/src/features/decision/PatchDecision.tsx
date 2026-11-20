import { useState } from 'react';
import { ArrowRight, Check, Pencil, Undo2, X } from 'lucide-react';
import { ApiError } from '../../api/client';
import { useAgent, useDecide } from '../../api/hooks';
import type { Decision } from '../../api/types';
import { Banner, Button, Card, Chip, ConfirmModal, DiffView, ErrorState, Loading, RuleChip, useToast } from '../../components/ui';
import { cn } from '../../lib/cn';
import { diffLines } from '../../lib/diff';
import { wordCount } from '../../lib/format';
import { GrowthMeter } from './Growth';
import { changeOp, useLineage } from './helpers';
import { OpChip } from './OpChip';
import { useRuleText } from './RuleChip';

const Ver = ({ id, cur, dashed }: { id: string; cur?: boolean; dashed?: boolean }) => (
  <span className={cn('rounded-lg border px-2.5 py-1 font-mono text-xs font-semibold', cur ? 'border-transparent bg-accent-tint text-accent-ink' : 'border-line bg-surface-2', dashed && 'border-dashed')}>{id}</span>
);

function diffStat(a: string, b: string) {
  const ops = diffLines(a, b);
  return { add: ops.filter((o) => o.t === 'add').length, del: ops.filter((o) => o.t === 'del').length };
}

export function PatchDecision({ runId, d, onDone }: { runId: string; d: Decision; onDone: () => void }) {
  const parent = useAgent(d.parent_version), patch = useAgent(d.patch_version);
  const lineage = useLineage(d.parent_version);
  const ruleText = useRuleText();
  const decide = useDecide();
  const { toast } = useToast();
  const [draft, setDraft] = useState<string | null>(null); // null = not editing
  const editing = draft !== null;
  const [askReject, setAskReject] = useState(false);

  const act = (action: 'go' | 'edit' | 'reject', system_prompt?: string) =>
    decide.mutate({ runId, decisionId: d.id, action, system_prompt }, {
      onSuccess: () => { toast(action === 'go' ? 'Recommendation accepted' : action === 'edit' ? 'Your edit was applied' : 'Patch rejected'); setDraft(null); onDone(); },
    });
  const err = decide.error instanceof ApiError ? decide.error : decide.error ? new ApiError(0, 'ERROR', String(decide.error)) : null;

  if (parent.isLoading || patch.isLoading) return <Loading label="Loading both prompts" />;
  const loadErr = parent.error ?? patch.error;
  if (loadErr) return <ErrorState error={loadErr} title="Could not load the prompts to compare" onRetry={() => { void parent.refetch(); void patch.refetch(); }} />;
  const parentText = parent.data?.system_prompt ?? '', patchText = patch.data?.system_prompt ?? '';
  const cur = draft ?? patchText;
  const words = editing ? wordCount(cur) : d.words_after || wordCount(patchText);
  const before = d.words_before || wordCount(parentText);
  const stat = diffStat(parentText, cur);
  const startEdit = () => { decide.reset(); setDraft(patchText); };

  return (
    <div className="space-y-[18px]">
      <Card tag={<span className="inline-flex items-center gap-1.5"><span className="dot-live h-[5px] w-[5px] rounded-full bg-current" aria-hidden />Decision needed</span>} tagTone="amber"
        label={<>{d.parent_version} → {d.patch_version} · proposed by the patcher · round {d.round}{d.attempt ? ` · attempt ${d.attempt}` : ''}</>}>
        <div className="flex flex-wrap items-center gap-2" aria-label="Version lineage">
          {lineage.map((v) => <span key={v} className="inline-flex items-center gap-2"><Ver id={v} cur={v === d.parent_version} /><ArrowRight size={14} className="text-ink-faint" aria-hidden /></span>)}
          <Ver id={d.patch_version ?? '?'} dashed />
          <span className="text-xs text-ink-faint">(proposed)</span>
        </div>
        <div className="mt-[18px] rounded-xl bg-accent-tint px-4 py-3.5 text-sm"><b>Patcher recommendation.</b> {d.recommendation || 'No recommendation text was provided.'}</div>
        <div className="mt-[18px]"><GrowthMeter before={before} after={words} /></div>
      </Card>

      <Card tag="What changed" label={`${d.change_log.length} change${d.change_log.length === 1 ? '' : 's'}`} bodyClassName="py-2 pb-2 pt-2">
        {d.change_log.length === 0 && <div className="py-4 text-sm text-ink-faint">The patcher did not list individual changes.</div>}
        {d.change_log.map((c, i) => (
          <div key={i} className="flex items-start gap-3 border-t border-line py-3 text-[13.5px] first:border-t-0">
            <OpChip op={changeOp(c)} />
            <div className="min-w-0 flex-1">
              <div>{c.change}</div>
              {c.rule_id && <div className="mt-1 text-xs text-ink-faint"><span className="font-mono">Rule {c.rule_id.replace(/^R/, "")}</span>{ruleText(c.rule_id) ? `: ${ruleText(c.rule_id)}` : ''}</div>}
            </div>
            {c.rule_id && <RuleChip id={c.rule_id} />}
          </div>
        ))}
      </Card>

      <Card tag="Prompt diff" label={<>{d.parent_version} vs {editing ? 'your edit' : d.patch_version} · <span className="text-good">+{stat.add}</span> <span className="text-flagged">-{stat.del}</span> lines</>} flush>
        <div className="p-3.5"><DiffView before={parentText} after={cur} /></div>
      </Card>

      {editing && (
        <Card tag="Inline prompt editor" tagTone="accent" label="the diffs below update as you type">
          <label htmlFor="edit-area" className="mb-[7px] block text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-soft">Prompt text for {d.patch_version}-edit</label>
          <textarea id="edit-area" rows={16} value={cur} spellCheck={false} onChange={(e) => { setDraft(e.target.value); if (err) decide.reset(); }}
            className="w-full resize-y rounded-[10px] border border-line bg-surface-2 px-[13px] py-2.5 font-mono text-[12.5px] leading-[1.55] transition focus:border-accent focus:bg-white focus:outline-none focus:shadow-[0_0_0_3px_var(--accent-tint)]" />
          <div className="mt-1.5 text-xs text-ink-faint">{wordCount(cur)} words</div>
          {err && (
            <Banner tone="bad" flush className="mt-3"><b>{err.status === 422 ? 'The server refused this edit' : err.code === 'DECISION_CLOSED' ? 'This decision was already closed' : 'Could not apply the edit'}</b> ({err.code}). <span className="break-words font-mono text-[12.5px]">{err.message}</span></Banner>
          )}
          <div className="mt-3.5 flex flex-wrap gap-2.5">
            <Button variant="primary" icon={<Check size={15} />} loading={decide.isPending} disabled={!cur.trim()} onClick={() => act('edit', cur)}>Apply my edit</Button>
            <Button onClick={() => { setDraft(null); decide.reset(); }}>Cancel</Button>
            <Button icon={<Undo2 size={15} />} onClick={() => setDraft(patchText)}>Reset to recommendation</Button>
          </div>
          <div className="mt-[18px] grid grid-cols-2 gap-3.5 max-[1000px]:grid-cols-1">
            <div><div className="mb-1.5 flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-soft">Your edit vs the patch <Chip>{d.patch_version}</Chip></div><DiffView before={patchText} after={cur} /></div>
            <div><div className="mb-1.5 flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-soft">Your edit vs the parent <Chip>{d.parent_version}</Chip></div><DiffView before={parentText} after={cur} /></div>
          </div>
        </Card>
      )}

      {!editing && (
        <Card className="sticky bottom-4 z-[5]" bodyClassName="!p-0">
          <div className="flex flex-wrap items-center justify-between gap-5 px-[22px] py-[18px]">
            <div>
              <div className="mb-1 text-[15px] font-bold">Your call</div>
              <div className="max-w-[56ch] text-[13px] text-ink-soft">The run has been waiting for your decision since {new Date(d.created_at).toLocaleTimeString('en-GB')} and stays paused until you choose. Editing opens an inline editor with a live diff against {d.parent_version}.</div>
            </div>
            <div className="flex flex-wrap justify-end gap-2.5">
              <Button variant="danger" icon={<X size={15} />} loading={decide.isPending && decide.variables?.action === 'reject'} onClick={() => setAskReject(true)}>Reject patch</Button>
              <Button icon={<Pencil size={15} />} onClick={startEdit}>Edit</Button>
              <Button variant="primary" icon={<Check size={15} />} loading={decide.isPending && decide.variables?.action === 'go'} onClick={() => act('go')}>Go with recommendation</Button>
            </div>
          </div>
          {err && <Banner tone="bad" className="border-t"><b>Could not record the decision</b> ({err.code}). <span className="font-mono text-[12.5px]">{err.message}</span></Banner>}
        </Card>
      )}
      <ConfirmModal open={askReject} onClose={() => setAskReject(false)} title="Reject this patch?" confirmLabel="Reject patch" cancelLabel="Keep reviewing" danger loading={decide.isPending} onConfirm={() => { setAskReject(false); act('reject'); }}>
        The run discards {d.patch_version} and moves to the next attempt, or ends the round if no attempts are left.
      </ConfirmModal>
    </div>
  );
}
