import { useState } from 'react';
import { VersionPicker } from '../../components/VersionPicker';
import { useAgent, useAgents } from '../../api/hooks';
import { Card, Chip, Empty, ErrorState, Loading } from '../../components/ui';
import { num } from '../../lib/format';
import { templateVars } from './fields';
import { EditPrompt } from './EditPrompt';
import type { PromptEdit } from './model';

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
  if (q.isLoading) return <Loading label="Loading agents" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  // legacy rows without a prompt on disk cannot be run, so the picker does not offer them
  const usable = (q.data ?? []).filter((a) => a.has_prompt !== false);
  if (!usable.length) return <Empty title="No agents registered yet">Paste a prompt to create the first one, or connect a URL.</Empty>;
  return (
    <>
      <VersionPicker variant="list" label="Agent versions in the database" value={value} onChange={onSelect} maxHeight={380} />
      <p className="mt-3 text-xs text-ink-faint">{usable.length} agent versions with a prompt, read live from the registry. The selected version becomes v0 of this run; the patcher edits copies of it.</p>
      {value && <PromptPreview id={value} />}
      {value && <EditPrompt key={value} baseId={value} edit={edit} onChange={onEdit} />}
    </>
  );
}
