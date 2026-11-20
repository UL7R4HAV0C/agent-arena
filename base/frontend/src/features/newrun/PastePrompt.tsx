import { useMemo, useState } from 'react';
import { CheckCircle2, Sparkles } from 'lucide-react';
import { ApiError } from '../../api/client';
import { useAgents, useCreateAgent } from '../../api/hooks';
import { Banner, Button, Chip, Segmented, useToast } from '../../components/ui';
import { wordCount } from '../../lib/format';
import { Field, inputCls, templateVars } from './fields';

/** Same rule as the API (routes_agents._ID). */
export const AGENT_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$/;
type Verif = 'inherit' | 'otp' | 'conversational';

export function PastePrompt({ onCreated }: { onCreated: (id: string) => void }) {
  const [id, setId] = useState('');
  const [prompt, setPrompt] = useState('');
  const [parent, setParent] = useState('');
  const [verif, setVerif] = useState<Verif>('inherit');
  const [touched, setTouched] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const agents = useAgents();
  const create = useCreateAgent();
  const { toast } = useToast();
  const words = wordCount(prompt);
  const vars = useMemo(() => templateVars(prompt), [prompt]);
  const idErr = id && !AGENT_ID_RE.test(id) ? 'Use letters, digits, dot, dash or underscore; start with a letter or digit; at most 63 characters.' : null;
  const idTaken = !!id && !!agents.data?.some((a) => a.id === id);
  const promptErr = touched && words < 20 ? 'Paste at least 20 words so the personas have something real to attack.' : null;
  const canCreate = !!id && !idErr && !idTaken && words >= 20;
  const why = canCreate ? null : !id ? 'Enter an agent id to create the agent.' : idErr ? 'Fix the agent id first.' : idTaken ? `The id ${id} is already taken, pick another.` : `The prompt needs ${20 - words} more ${20 - words === 1 ? 'word' : 'words'} (minimum 20).`;

  const submit = () => {
    setTouched(true);
    if (!canCreate) return;
    setDone(null);
    create.mutate(
      { id, system_prompt: prompt, ...(parent ? { parent_id: parent } : {}), ...(verif !== 'inherit' ? { verification: verif } : {}) },
      { onSuccess: (a) => { setDone(a.id); toast(`Agent ${a.id} created and selected`); onCreated(a.id); } },
    );
  };
  const err = create.error instanceof ApiError ? create.error : create.error ? new ApiError(0, 'ERROR', String(create.error)) : null;
  const errHelp = err && ({ AGENT_EXISTS: 'An agent with this id exists. Pick another id.', INVALID_ID: 'The id was refused by the server.', INVALID_PROMPT: 'The server rejected the prompt text.', INVALID_TOOLS: 'The server rejected the tool list.' } as Record<string, string>)[err.code];

  return (
    <div>
      <div className="grid grid-cols-2 gap-[18px] max-[700px]:grid-cols-1">
        <Field label="Agent id" hint="Becomes the version id, for example my-bot-v1." error={idErr ?? (idTaken ? `${id} already exists in the database.` : null)}>
          {(fid) => <input id={fid} value={id} onChange={(e) => { setId(e.target.value.trim()); setDone(null); create.reset(); }} placeholder="my-bot-v1" spellCheck={false} autoComplete="off" aria-invalid={!!idErr || idTaken} className={inputCls} />}
        </Field>
        <Field label="Parent version (optional)" hint="Copies guardrails and tool policy from this version. Empty uses the default root.">
          {(fid) => (
            <select id={fid} value={parent} onChange={(e) => setParent(e.target.value)} className={inputCls}>
              <option value="">none (default root)</option>
              {(agents.data ?? []).map((a) => <option key={a.id} value={a.id}>{a.id}</option>)}
            </select>
          )}
        </Field>
      </div>
      <div className="mb-[18px]">
        <div className="mb-[7px] block text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-soft">Verification flow</div>
        <Segmented<Verif> label="Verification flow" value={verif} onChange={setVerif} items={[{ key: 'inherit', label: 'inherit' }, { key: 'otp', label: 'otp' }, { key: 'conversational', label: 'conversational' }]} />
        <div className="mt-1.5 text-xs text-ink-faint">How the agent verifies the borrower before sharing account details. Inherit takes it from the parent.</div>
      </div>
      <Field label="System prompt (becomes the v0 agent)" error={promptErr}>
        {(fid) => <textarea id={fid} rows={12} value={prompt} spellCheck={false} onChange={(e) => { setPrompt(e.target.value); setDone(null); }} onBlur={() => setTouched(true)} placeholder="Paste the full system prompt of the bot you want to test..." className={`${inputCls} resize-y text-[12.5px] leading-[1.55]`} />}
      </Field>
      <div className="mb-[18px] flex flex-wrap items-center gap-3">
        <Chip>{words} {words === 1 ? 'word' : 'words'}</Chip>
        <Chip>{prompt.length} chars</Chip>
        <span className="text-[13px] text-ink-soft">Detected template variables:</span>
        {vars.length ? vars.map((v) => <Chip key={v} tone="accent">{`{{${v}}}`}</Chip>) : <span className="text-[13px] text-ink-faint">none found</span>}
      </div>
      {err && (
        <Banner tone="bad" flush className="mb-3.5">
          <b>{err.status === 409 ? 'Already exists' : err.status === 422 ? 'The server refused this agent' : 'Could not create the agent'}</b> ({err.code}). {errHelp && <>{errHelp} </>}<span className="font-mono text-[12.5px]">{err.message}</span>
        </Banner>
      )}
      {done && <Banner tone="ok" flush icon={<CheckCircle2 size={16} className="text-good" />} className="mb-3.5"><b>{done}</b> created and selected. Continue to the test configuration.</Banner>}
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="primary" icon={<Sparkles size={15} />} loading={create.isPending} disabled={!canCreate} onClick={submit}>Create agent</Button>
        {why && <span className="text-[13px] text-ink-soft" role="status" data-testid="create-why">{why}</span>}
      </div>
    </div>
  );
}
