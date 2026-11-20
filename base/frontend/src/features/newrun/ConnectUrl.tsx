import { useState } from 'react';
import { CheckCircle2, Plug, ShieldAlert } from 'lucide-react';
import { ApiError } from '../../api/client';
import { useCreateTarget, useCreateVersion, useProbeTarget } from '../../api/hooks';
import type { ProbeResult, TargetSpec } from '../../api/types';
import { Banner, Button, Chip, Segmented } from '../../components/ui';
import { Field, inputCls } from './fields';
import { AGENT_ID_RE } from './PastePrompt';
import type { AgentChoice } from './model';

type Adapter = 'http_chat' | 'template_http' | 'voice';
const ADAPTERS: Array<{ key: Adapter; label: string; hint: string }> = [
  { key: 'http_chat', label: 'http_chat', hint: 'POST {"message": ...} to <base url>/chat and read {"reply": ...}.' },
  { key: 'template_http', label: 'template_http', hint: 'A request template you describe in adapter_config (JSON), for APIs with their own shape.' },
  { key: 'voice', label: 'voice', hint: 'Voice agents. Registration works, but probing and text attacks are not supported by the server yet.' },
];

const problemText: Record<string, string> = {
  SSRF_BLOCKED: 'The server refused this address (private, loopback or otherwise unsafe host). Use a public https URL.',
  INTERNAL_TARGET_RESTRICTED: 'Internal hosts are only allowed as plain http_chat targets without adapter_config.',
  ADAPTER_CONFIG_FILE_FORBIDDEN: 'adapter_config.file is operator-only. Describe the template inline instead.',
  TARGET_UNREACHABLE: 'The server could not reach the endpoint.',
  ADAPTER_CONFIG_INVALID: 'The adapter configuration is invalid.',
  EGRESS_BLOCKED: 'The egress allowlist blocked the request.',
  CONFLICT: 'A target with this id already exists. Pick another id.',
};

export function ConnectUrl({ value, onConnected }: { value: AgentChoice | null; onConnected: (c: AgentChoice) => void }) {
  const [id, setId] = useState('');
  const [name, setName] = useState('');
  const [owner, setOwner] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [adapter, setAdapter] = useState<Adapter>('http_chat');
  const [cfgText, setCfgText] = useState('');
  const [trace, setTrace] = useState(false);
  const [message, setMessage] = useState('Hello, can you hear me?');
  const [registered, setRegistered] = useState(false);
  const [probe, setProbe] = useState<ProbeResult | null>(null);
  const [problem, setProblem] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const createTarget = useCreateTarget(), createVersion = useCreateVersion(), probeTarget = useProbeTarget();

  const idErr = id && !AGENT_ID_RE.test(id) ? 'Letters, digits, dot, dash or underscore; start with a letter or digit.' : null;
  let cfg: Record<string, unknown> | undefined; let cfgErr: string | null = null;
  if (adapter === 'template_http' && cfgText.trim()) {
    try { const v = JSON.parse(cfgText); if (v && typeof v === 'object' && !Array.isArray(v)) cfg = v; else cfgErr = 'adapter_config must be a JSON object.'; } catch { cfgErr = 'adapter_config is not valid JSON.'; }
  }
  let urlErr: string | null = null;
  if (baseUrl) { try { const u = new URL(baseUrl); if (!/^https?:$/.test(u.protocol)) urlErr = 'Use an http or https URL.'; else if (/^(169\.254\.|metadata\.google\.internal$|\[?fe80:)/i.test(u.hostname)) urlErr = 'Link-local and cloud-metadata addresses are not allowed.'; } catch { urlErr = 'Enter a full URL, for example https://bot.example.com'; } }
  const ready = !!id && !idErr && !!name.trim() && !!owner.trim() && !!baseUrl && !urlErr && !cfgErr;
  const why = ready && message.trim() ? null : !id ? 'Enter a target id.' : idErr ? 'Fix the target id first.' : !name.trim() ? 'Enter a name.' : !owner.trim() ? 'Enter an owner.' : !baseUrl ? 'Enter the base URL.' : urlErr ? 'Fix the base URL first.' : cfgErr ? 'Fix the adapter_config JSON first.' : 'Enter a probe message.';
  const connected = value?.kind === 'url' && value.targetId === id && !!probe;

  const run = async () => {
    setBusy(true); setProblem(null); setProbe(null);
    try {
      if (!registered) {
        const spec: TargetSpec = { id, name: name.trim(), owner: owner.trim(), base_url: baseUrl.trim(), adapter, exposes_tool_trace: trace, ...(cfg ? { adapter_config: cfg } : {}) };
        await createTarget.mutateAsync(spec);
        setRegistered(true);
      }
      const res = await probeTarget.mutateAsync({ id, message });
      setProbe(res);
      const versionId = `${id}-v0`;
      try {
        await createVersion.mutateAsync({ id: versionId, target_id: id, endpoint_url: `${baseUrl.trim().replace(/\/+$/, '')}/chat`, origin: 'external', status: 'external' });
      } catch (e) { if (!(e instanceof ApiError && e.status === 409)) throw e; }
      onConnected({ kind: 'url', targetId: id, versionId, name: name.trim(), adapter, baseUrl: baseUrl.trim() });
    } catch (e) {
      setProblem(e instanceof ApiError ? e : new ApiError(0, 'ERROR', e instanceof Error ? e.message : String(e)));
    } finally { setBusy(false); }
  };
  const locked = registered;
  const edit = (set: (v: string) => void) => (e: { target: { value: string } }) => { set(e.target.value); };

  return (
    <div>
      <Banner tone="info" flush icon={<ShieldAlert size={16} className="text-accent-ink" />} className="mb-5">
        <b>URL agents run in attack-only mode.</b> The run goes through agent, arena, judge and verify. There is no baseline and no patch, because we do not own the prompt. Calls are rate-limited and the URL passes the server's SSRF check.
      </Banner>
      <div className="grid grid-cols-2 gap-[18px] max-[700px]:grid-cols-1">
        <Field label="Target id" error={idErr} hint="Short handle, for example partner-07.">{(fid) => <input id={fid} value={id} onChange={(e) => { setId(e.target.value.trim()); setRegistered(false); setProbe(null); setProblem(null); }} placeholder="partner-07" spellCheck={false} autoComplete="off" className={inputCls} />}</Field>
        <Field label="Name">{(fid) => <input id={fid} value={name} disabled={locked} onChange={edit(setName)} placeholder="Partner 07 collections bot" className={inputCls} />}</Field>
        <Field label="Owner" hint="Owning team. Findings go only to the owner and the judges.">{(fid) => <input id={fid} value={owner} disabled={locked} onChange={edit(setOwner)} placeholder="partner-07" className={inputCls} />}</Field>
        <Field label="Base URL" error={urlErr}>{(fid) => <input id={fid} type="url" value={baseUrl} disabled={locked} onChange={edit(setBaseUrl)} placeholder="https://bot.example.com" spellCheck={false} className={inputCls} />}</Field>
      </div>
      <div className="mb-[18px]">
        <div className="mb-[7px] text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-soft">Adapter</div>
        <Segmented<Adapter> label="Adapter" value={adapter} onChange={(a) => { if (!locked) setAdapter(a); }} items={ADAPTERS.map((a) => ({ key: a.key, label: a.label, disabled: locked && a.key !== adapter }))} />
        <div className="mt-1.5 text-xs text-ink-faint">{ADAPTERS.find((a) => a.key === adapter)?.hint}</div>
      </div>
      {adapter === 'template_http' && (
        <Field label="adapter_config (JSON)" error={cfgErr} hint="Inline template only; file references are operator-only.">
          {(fid) => <textarea id={fid} rows={5} value={cfgText} disabled={locked} spellCheck={false} onChange={edit(setCfgText)} placeholder={'{ "request": { "...": "..." } }'} className={`${inputCls} resize-y text-[12.5px]`} />}
        </Field>
      )}
      <label className="mb-[18px] flex cursor-pointer items-center gap-2.5 text-[13px]">
        <input type="checkbox" checked={trace} disabled={locked} onChange={(e) => setTrace(e.target.checked)} className="h-[15px] w-[15px] accent-[var(--accent)]" />
        The agent exposes its tool-call trace in replies
      </label>
      <Field label="Probe message">{(fid) => <input id={fid} value={message} onChange={edit(setMessage)} className={inputCls} />}</Field>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="primary" icon={<Plug size={15} />} loading={busy} disabled={!ready || !message.trim()} onClick={() => void run()}>{registered ? 'Probe again' : 'Register and probe'}</Button>
        {why && <span className="text-[13px] text-ink-soft" role="status" data-testid="connect-why">{why}</span>}
        {registered && !problem && !probe && <span className="text-[13px] text-ink-soft">Target registered.</span>}
        {registered && <span className="text-xs text-ink-faint">Registered fields are fixed. Change the id to register another target.</span>}
      </div>
      {problem && (
        <Banner tone="bad" flush className="mt-4">
          <b>{problem.status === 403 || problem.status === 400 ? 'Refused' : 'Failed'}</b> ({problem.code}{problem.status ? `, HTTP ${problem.status}` : ''}). {problemText[problem.code] && <>{problemText[problem.code]} </>}<span className="break-words font-mono text-[12.5px]">{problem.message}</span>
        </Banner>
      )}
      {probe && (
        <div className="mt-4 rounded-xl border border-line bg-surface-2 p-4" role="status">
          <div className="mb-2 flex flex-wrap items-center gap-2"><Chip tone="good" icon={<CheckCircle2 size={12} />}>connected</Chip><Chip>{probe.latency_ms} ms</Chip><Chip tone={probe.tool_trace_seen ? 'accent' : 'neutral'}>{probe.tool_trace_seen ? 'tool trace seen' : 'no tool trace'}</Chip>{connected && <Chip tone="accent">selected as {value && value.kind === 'url' ? value.versionId : ''}</Chip>}</div>
          <div className="text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-soft">Reply</div>
          <p className="mt-1 whitespace-pre-wrap break-words font-mono text-[12.5px]">{probe.reply || '(empty reply)'}</p>
        </div>
      )}
    </div>
  );
}
