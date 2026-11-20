import { useMemo, useState } from 'react';
import { Check, Pencil, X } from 'lucide-react';
import { useAgent, useAgents } from '../../api/hooks';
import { Banner, Button, Chip, DiffView, Loading } from '../../components/ui';
import { wordCount } from '../../lib/format';
import { Field, inputCls } from './fields';
import type { PromptEdit } from './model';
import { AGENT_ID_RE } from './PastePrompt';

/** Free id for the edited copy: `<base>-edit`, then `-edit2`, `-edit3`. Ids are case-insensitive on the server. */
export function suggestEditId(base: string, taken: string[]) {
  const low = new Set(taken.map((t) => t.toLowerCase()));
  let id = `${base}-edit`;
  for (let n = 2; low.has(id.toLowerCase()); n++) id = `${base}-edit${n}`;
  return id;
}

/** "Edit prompt before running": the new version is only created when the run starts (POST /agents with parent_id), so abandoning the wizard leaves nothing behind. */
export function EditPrompt({ baseId, edit, onChange }: { baseId: string; edit: PromptEdit | undefined; onChange: (e: PromptEdit | undefined) => void }) {
  const detail = useAgent(baseId);
  const agents = useAgents();
  const [open, setOpen] = useState(false);
  const [prompt, setPrompt] = useState('');
  const [note, setNote] = useState('');
  const [newId, setNewId] = useState('');
  const base = detail.data?.system_prompt ?? '';
  const taken = useMemo(() => (agents.data ?? []).map((a) => a.id), [agents.data]);
  const words = wordCount(prompt);
  const idErr = newId && !AGENT_ID_RE.test(newId) ? 'Use letters, digits, dot, dash or underscore; start with a letter or digit.' : newId && taken.some((t) => t.toLowerCase() === newId.toLowerCase()) ? `${newId} already exists.` : null;
  const unchanged = prompt.trim() === base.trim();
  const can = !!newId && !idErr && words > 0 && !unchanged;

  const begin = () => {
    setPrompt(edit?.prompt ?? base); setNote(edit?.note ?? ''); setNewId(edit?.newId ?? suggestEditId(baseId, taken)); setOpen(true);
  };
  if (!open) {
    return (
      <div className="mt-[18px] flex flex-wrap items-center gap-3">
        <Button icon={<Pencil size={15} />} onClick={begin} disabled={!detail.data}>{edit ? 'Change the edit' : 'Edit prompt before running'}</Button>
        {edit
          ? <><Chip tone="accent">edited: will run as {edit.newId}</Chip><button type="button" onClick={() => onChange(undefined)} className="cursor-pointer border-0 bg-transparent p-0 text-xs font-semibold text-accent-ink">Discard the edit</button></>
          : <span className="text-[12.5px] text-ink-faint">Optional. Creates a new version from <span className="font-mono">{baseId}</span> and runs that one.</span>}
      </div>
    );
  }
  return (
    <div className="mt-[18px] rounded-[14px] border border-accent/40 bg-surface p-4">
      <div className="mb-3 flex items-center justify-between gap-3">
        <div className="text-[13px] font-semibold">Edit the system prompt of <span className="font-mono">{baseId}</span></div>
        <button type="button" aria-label="Close editor" onClick={() => setOpen(false)} className="cursor-pointer rounded-full border-0 bg-transparent p-1 text-ink-soft hover:text-ink"><X size={16} /></button>
      </div>
      {detail.isLoading ? <Loading label="Loading prompt" /> : (
        <>
          <Field label="System prompt" hint="Checked by the server exactly like a pasted prompt (template variables, length) when the run starts.">
            {(fid) => <textarea id={fid} rows={14} value={prompt} spellCheck={false} onChange={(e) => setPrompt(e.target.value)} className={`${inputCls} resize-y text-[12.5px] leading-[1.55]`} />}
          </Field>
          <div className="grid grid-cols-2 gap-[18px] max-[700px]:grid-cols-1">
            <Field label="Change note" hint="Saved in the new version's change log.">
              {(fid) => <input id={fid} value={note} onChange={(e) => setNote(e.target.value)} maxLength={200} placeholder="e.g. tighten the waiver rule" className={inputCls} />}
            </Field>
            <Field label="New version id" error={idErr}>
              {(fid) => <input id={fid} value={newId} onChange={(e) => setNewId(e.target.value.trim())} spellCheck={false} autoComplete="off" aria-invalid={!!idErr} className={inputCls} />}
            </Field>
          </div>
          <div className="mb-3 flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-soft">Diff vs <Chip>{baseId}</Chip><Chip>{words} words</Chip></div>
          {unchanged ? <Banner tone="info" flush>No changes yet. Edit the prompt above to create a new version.</Banner> : <DiffView before={base} after={prompt} />}
          <div className="mt-4 flex items-center justify-end gap-3">
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button variant="primary" icon={<Check size={15} />} disabled={!can} onClick={() => { onChange({ newId, prompt, note: note.trim() }); setOpen(false); }}>Use this edit</Button>
          </div>
        </>
      )}
    </div>
  );
}
