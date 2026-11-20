import { useState } from 'react';
import { Check } from 'lucide-react';
import { useAgent, useAgents } from '../../api/hooks';
import type { AgentListItem } from '../../api/types';
import { Card, Chip, Empty, ErrorState, Loading, ScrollBox } from '../../components/ui';
import { cn } from '../../lib/cn';
import { num, timeAgo } from '../../lib/format';
import { templateVars } from './fields';
import { EditPrompt } from './EditPrompt';
import type { PromptEdit } from './model';

const statusTone = (s: string) => (s === 'promoted' ? 'good' : s === 'rejected' ? 'flagged' : 'neutral');

function AgentCard({ a, selected, onSelect }: { a: AgentListItem; selected: boolean; onSelect: () => void }) {
  return (
    <button type="button" aria-pressed={selected} onClick={onSelect}
      className={cn('block w-full cursor-pointer overflow-hidden rounded-[14px] border bg-surface p-0 text-left font-[inherit] text-inherit transition duration-[180ms] ease-ease hover:-translate-y-0.5 hover:shadow-[0_14px_24px_-18px_var(--shadow-2)]', selected ? 'border-accent shadow-[0_0_0_3px_var(--accent-tint)]' : 'border-line')}>
      <div className="flex items-center justify-between gap-3 border-b border-line bg-surface-2 px-4 py-2.5">
        <Chip tone={statusTone(a.status)}>{a.status}</Chip>
        <span className="flex items-center gap-1.5 font-mono text-[11px] text-ink-faint">{a.origin}{selected && <Check size={13} className="text-accent-ink" aria-label="selected" />}</span>
      </div>
      <div className="px-4 pb-4 pt-3.5">
        <div className="break-all font-mono text-[15px] font-bold">{a.id}</div>
        <div className="mb-2.5 mt-1 text-[12.5px] text-ink-soft">{a.parent_id ? <>patched from <span className="font-mono">{a.parent_id}</span></> : 'root version, no parent'}{a.created_at && <span className="text-ink-faint"> · {timeAgo(a.created_at)}</span>}</div>
        <div className="flex flex-wrap gap-1.5">
          <Chip tone="accent">{num(a.words)} words</Chip>
          <Chip>{a.verification}</Chip>
          <Chip>{a.tools.length} tools</Chip>
        </div>
      </div>
    </button>
  );
}

function VarChips({ vars }: { vars: string[] }) {
  const [all, setAll] = useState(false);
  const shown = all ? vars : vars.slice(0, 8);
  if (!vars.length) return <span className="text-ink-faint">none</span>;
  return (
    <>
      {shown.map((v) => <Chip key={v} tone="accent">{`{{${v}}}`}</Chip>)}
      {vars.length > 8 && <button type="button" onClick={() => setAll(!all)} className="cursor-pointer border-0 bg-transparent p-0 text-xs font-semibold text-accent-ink">{all ? 'show fewer' : `+${vars.length - 8} more`}</button>}
    </>
  );
}

function PromptPreview({ id }: { id: string }) {
  const q = useAgent(id);
  return (
    <Card tag="prompt preview" tagTone="accent" label={id} className="mt-[18px]" bodyClassName="space-y-3.5">
      {q.isLoading ? <Loading label="Loading prompt" /> : q.error ? <ErrorState error={q.error} onRetry={() => void q.refetch()} /> : q.data && (
        <>
          <div className="flex flex-wrap items-center gap-2 text-[12.5px] text-ink-soft">
            <span>{num(q.data.words)} words</span>
            <span className="text-ink-faint">·</span>
            <span>template variables:</span>
            <VarChips vars={q.data.template_vars.length ? q.data.template_vars : templateVars(q.data.system_prompt)} />
          </div>
          <div className="flex flex-wrap gap-1.5">{q.data.tools.map((t) => <Chip key={t}>{t}()</Chip>)}</div>
          <pre tabIndex={0} aria-label={`System prompt of ${id}`} className="m-0 max-h-[300px] overflow-y-auto whitespace-pre-wrap rounded-xl border border-line bg-surface-2 px-4 py-3.5 font-mono text-xs leading-[1.55]">{q.data.system_prompt}</pre>
        </>
      )}
    </Card>
  );
}

export function OwnAgentPicker({ value, edit, onSelect, onEdit }: { value: string | null; edit?: PromptEdit; onSelect: (id: string) => void; onEdit: (e: PromptEdit | undefined) => void }) {
  const q = useAgents();
  const [all, setAll] = useState(false);
  if (q.isLoading) return <Loading label="Loading agents" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  // legacy rows without a prompt on disk cannot be run, so they are not offered; the newest few show first
  const usable = (q.data ?? []).filter((a) => a.has_prompt !== false);
  const sorted = [...usable].sort((x, y) => (y.created_at ?? '').localeCompare(x.created_at ?? ''));
  const LIMIT = 8;
  const agents = all || sorted.length <= LIMIT ? sorted : [...sorted.slice(0, LIMIT), ...sorted.slice(LIMIT).filter((a) => a.id === value || !a.parent_id)];
  if (!usable.length) return <Empty title="No agents registered yet">Paste a prompt to create the first one, or connect a URL.</Empty>;
  return (
    <>
      <ScrollBox className="grid max-h-[520px] grid-cols-2 gap-3.5 p-1 max-[700px]:grid-cols-1" role="group" aria-label="Agents in the database">
        {agents.map((a) => <AgentCard key={a.id} a={a} selected={value === a.id} onSelect={() => onSelect(a.id)} />)}
      </ScrollBox>
      <p className="mt-3 text-xs text-ink-faint">{usable.length} agent versions with a prompt, read live from the registry. {sorted.length > LIMIT && <button type="button" onClick={() => setAll((v) => !v)} className="cursor-pointer border-0 bg-transparent p-0 text-xs font-semibold text-accent-ink">{all ? 'Show the newest 8 only' : `Show all ${sorted.length}`}</button>} The selected version becomes v0 of this run; the patcher edits copies of it.</p>
      {value && <PromptPreview id={value} />}
      {value && <EditPrompt key={value} baseId={value} edit={edit} onChange={onEdit} />}
    </>
  );
}
