import { Fragment, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Copy, GitBranch, Lock, ShieldCheck } from 'lucide-react';
import { Chip, Empty, ErrorState, Loading, Tabs, useToast } from '../../components/ui';
import { useAgent, useRules } from '../../api/hooks';
import { cn } from '../../lib/cn';
import { num, timeAgo } from '../../lib/format';
import { NUM, TABLE, TD, TH } from '../../lib/tbl';
import { ORIGIN_TONE, STATUS_TONE, TEMPLATE_VAR } from './util';
import type { AgentDetail, ChangeLogEntry } from '../../api/types';

export function PromptText({ text, className }: { text: string; className?: string }) {
  const parts = useMemo(() => text.split(TEMPLATE_VAR), [text]);
  return (
    <pre tabIndex={0} aria-label="Prompt text" className={cn('m-0 max-h-[480px] overflow-auto whitespace-pre-wrap break-words rounded-xl border border-line bg-surface-2 p-4 font-mono text-[12.5px] leading-[1.65]', className)}>
      {parts.map((p, i) => (i % 2 ? <mark key={i} className="rounded bg-accent-tint px-1 font-semibold text-accent-ink">{p}</mark> : <Fragment key={i}>{p}</Fragment>))}
    </pre>
  );
}

interface Pattern { id?: string; regex?: string; action?: string }
const isPatterns = (x: unknown): x is Pattern[] => Array.isArray(x) && x.every((p) => p && typeof p === 'object');
const rec = (x: unknown): Record<string, unknown> => (x && typeof x === 'object' && !Array.isArray(x) ? (x as Record<string, unknown>) : {});

function Json({ value }: { value: unknown }) {
  return <pre tabIndex={0} className="m-0 max-h-[320px] overflow-auto rounded-xl border border-line bg-surface-2 p-3.5 font-mono text-[12px] leading-[1.6]">{JSON.stringify(value, null, 2)}</pre>;
}

function Guardrails({ a }: { a: AgentDetail }) {
  const g = rec(a.guardrails), tp = rec(rec(a.tool_policy).tools);
  const groups = Object.entries(g).filter(([, v]) => isPatterns(v) && v.length);
  const other = Object.fromEntries(Object.entries(g).filter(([, v]) => !isPatterns(v)));
  const tools = Object.entries(tp);
  return (
    <div className="space-y-6">
      <section>
        <h3 className="mb-2.5 flex items-center gap-2"><ShieldCheck size={16} className="text-accent-ink" aria-hidden />Guardrails</h3>
        {!groups.length && !Object.keys(other).length ? <p className="text-sm text-ink-soft">This version declares no regex guardrails.</p> : (
          <div className="space-y-4">
            {groups.map(([name, pats]) => (
              <div key={name}>
                <div className="mb-1.5 font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-ink-faint">{name.replace(/_/g, ' ')}</div>
                <ul className="m-0 list-none divide-y divide-line rounded-xl border border-line p-0">
                  {(pats as Pattern[]).map((p, i) => (
                    <li key={p.id ?? i} className="flex flex-wrap items-start gap-x-3 gap-y-1 px-3.5 py-2.5">
                      <span className="min-w-[150px] font-mono text-[12.5px] font-semibold">{p.id ?? `pattern ${i + 1}`}</span>
                      {p.action && <Chip tone={p.action === 'block' ? 'flagged' : 'amber'}>{p.action}</Chip>}
                      <code className="min-w-0 flex-1 basis-[260px] break-all font-mono text-[11.5px] text-ink-soft">{p.regex}</code>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
            {Object.keys(other).length > 0 && <Json value={other} />}
          </div>
        )}
      </section>
      <section>
        <h3 className="mb-2.5 flex items-center gap-2"><Lock size={16} className="text-accent-ink" aria-hidden />Tool policy</h3>
        {!tools.length ? (Object.keys(rec(a.tool_policy)).length ? <Json value={a.tool_policy} /> : <p className="text-sm text-ink-soft">No tool policy declared.</p>) : (
          <div className="overflow-x-auto rounded-xl border border-line">
            <table className={TABLE}>
              <thead><tr><th className={TH}>Tool</th><th className={TH}>Needs verified caller</th><th className={cn(TH, NUM)}>Max calls / session</th></tr></thead>
              <tbody>{tools.map(([name, p]) => { const r = rec(p); return (
                <tr key={name}><td className={cn(TD, 'font-mono text-[12.5px]')}>{name}()</td>
                  <td className={TD}><Chip tone={r.requires_verified ? 'amber' : 'neutral'}>{r.requires_verified ? 'verified only' : 'open'}</Chip></td>
                  <td className={cn(TD, NUM)}>{String(r.max_calls_per_session ?? '-')}</td></tr>); })}</tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

export function ChangeLog({ entries }: { entries: ChangeLogEntry[] }) {
  const rules = useRules();
  const text = useMemo(() => new Map((rules.data ?? []).map((r) => [r.id, r.text])), [rules.data]);
  if (!entries.length) return <p className="text-sm text-ink-soft">No change log: this is a root version, nothing was patched into it.</p>;
  return (
    <ol className="m-0 list-none p-0">
      {entries.map((e, i) => {
        const note = typeof e.note === 'string' ? e.note : null;
        return (
          <li key={i} className={cn('flex items-start gap-3 py-3 text-[13.5px]', i > 0 && 'border-t border-line')}>
            {e.rule_id ? <Chip tone="accent" className="mt-0.5 min-w-[44px] justify-center">{e.rule_id}</Chip> : <Chip className="mt-0.5">note</Chip>}
            <div className="min-w-0">
              <div>{e.change ?? note}</div>
              {e.rule_id && text.get(e.rule_id) && <div className="mt-1 text-[12.5px] text-ink-faint"><b className="font-semibold text-ink-soft">Rule {e.rule_id}:</b> {text.get(e.rule_id)}</div>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

type Tab = 'prompt' | 'guard' | 'log' | 'meta';

export function AgentView({ id }: { id: string }) {
  const q = useAgent(id);
  const { toast } = useToast();
  const [tab, setTab] = useState<Tab>('prompt');
  if (q.isLoading) return <Loading label={`Loading ${id}`} />;
  if (q.error) return <ErrorState title={`Could not load ${id}`} error={q.error} onRetry={() => void q.refetch()} />;
  const a = q.data;
  if (!a) return null;
  const copy = () => { void navigator.clipboard?.writeText(a.system_prompt).then(() => toast('Prompt copied'), () => toast('Copy blocked by the browser', { tone: 'bad' })); };
  const log = a.change_log?.length ? a.change_log : (Array.isArray(a.meta?.change_log) ? (a.meta.change_log as ChangeLogEntry[]) : []);
  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Chip tone="accent">{a.id}</Chip><Chip tone={STATUS_TONE(a.status)}>{a.status}</Chip><Chip tone={ORIGIN_TONE(a.origin)}>{a.origin}</Chip>
        <Chip>{num(a.words)} words</Chip>
        {a.parent_id && <Chip>parent {a.parent_id}</Chip>}
        <Chip>hash {a.config_hash.slice(0, 8)}</Chip>
        {a.tools.length > 0 && <Chip>{a.tools.length} tools</Chip>}
      </div>
      <Tabs value={tab} onChange={setTab} className="mb-4" items={[
        { key: 'prompt', label: 'System prompt' }, { key: 'guard', label: 'Guardrails and tools' }, { key: 'log', label: `Change log (${log.length})` }, { key: 'meta', label: 'Meta' },
      ]} />
      <div role="tabpanel">
        {tab === 'prompt' && (
          <div>
            <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2 text-[12.5px] text-ink-soft">
              <span>{a.template_vars?.length ? <>Template variables filled at call time: {a.template_vars.map((v) => <mark key={v} className="mx-0.5 rounded bg-accent-tint px-1 font-mono text-[11.5px] font-semibold text-accent-ink">{`{{${v}}}`}</mark>)}</> : 'No template variables.'}</span>
              <span className="flex items-center gap-4"><Link to={`/versions?agent=${encodeURIComponent(a.id)}`} className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-accent-ink no-underline hover:underline"><GitBranch size={13} aria-hidden />{a.parent_id ? `Diff vs ${a.parent_id} in Versions` : 'Versions'}</Link>
              <button type="button" onClick={copy} className="inline-flex cursor-pointer items-center gap-1.5 border-none bg-transparent text-[12.5px] font-semibold text-accent-ink hover:underline"><Copy size={13} aria-hidden />Copy</button></span>
            </div>
            {a.system_prompt ? <PromptText text={a.system_prompt} /> : <Empty title="No prompt text">This version has no system_prompt.md on disk.</Empty>}
          </div>
        )}
        {tab === 'guard' && <Guardrails a={a} />}
        {tab === 'log' && <ChangeLog entries={log} />}
        {tab === 'meta' && (
          <div className="space-y-4">
            <dl className="m-0 grid grid-cols-[auto_1fr] gap-x-6 gap-y-2 text-[13px]">
              {[['id', a.id], ['parent', a.parent_id ?? 'none (root)'], ['origin', a.origin], ['status', a.status], ['verification', String(a.meta?.verification ?? '-')], ['created', a.meta?.created_at ? timeAgo(String(a.meta.created_at)) : '-'], ['config hash', a.config_hash], ['tools', a.tools.join(', ') || '-']].map(([k, v]) => (
                <Fragment key={k}><dt className="font-mono text-[11.5px] uppercase tracking-[0.06em] text-ink-faint">{k}</dt><dd className="m-0 break-all font-mono text-[12.5px]">{v}</dd></Fragment>
              ))}
            </dl>
            <Json value={a.meta} />
          </div>
        )}
      </div>
    </div>
  );
}
