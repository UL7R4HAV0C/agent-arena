import { useState } from 'react';
import { AgentCards, VersionCards } from '../../components/AgentVersionBlocks';
import { useVersionFamilies } from '../../components/VersionPicker';
import { useAgent, useAgents } from '../../api/hooks';
import { Card, Chip, Empty, ErrorState, Loading, ScrollBox } from '../../components/ui';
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
  const { families, rootOf } = useVersionFamilies();
  const [picked, setPicked] = useState<string | null>(null);
  if (q.isLoading) return <Loading label="Loading agents" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  if (!families.length) return <Empty title="No agents registered yet">Paste a prompt to create the first one, or connect a URL.</Empty>;
  const root = picked ?? (value ? rootOf(value) : null);
  const fam = families.find((f) => f.root === root);
  const pickAgent = (r: string) => {
    setPicked(r);
    const rows = families.find((f) => f.root === r)?.rows ?? [];
    if (!value || rootOf(value) !== r) { const best = [...rows].sort((a, b) => (b.a.created_at ?? '').localeCompare(a.a.created_at ?? ''))[0]; if (best) onSelect(best.a.id); }
  };
  return (
    <>
      <h4 className="mb-2.5 mt-0 text-[13px] font-semibold">1. Choose the agent <span className="font-normal text-ink-faint">({families.length}: one per prompt family)</span></h4>
      <ScrollBox className="max-h-[300px] p-1"><AgentCards families={families} value={root} onPick={pickAgent} label="Agents in the database" /></ScrollBox>
      {fam && (
        <>
          <h4 className="mb-2.5 mt-5 text-[13px] font-semibold">2. Choose the version to run on <span className="font-normal text-ink-faint">({fam.rows.length} of {fam.root}, newest first; the selected one becomes v0 of this run)</span></h4>
          <VersionCards family={fam} value={value} onPick={onSelect} />
        </>
      )}
      {value && <PromptPreview id={value} />}
      {value && <EditPrompt key={value} baseId={value} edit={edit} onChange={onEdit} />}
    </>
  );
}
