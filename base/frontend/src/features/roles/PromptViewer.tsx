/** Read-only viewer for any registered prompt (GET /prompts/{name}): copy, word count, hash, registry versions. */
import { useState } from 'react';
import { Copy, Database } from 'lucide-react';
import { Chip, Empty, ErrorState, Loading, useToast } from '../../components/ui';
import { usePromptDetail } from '../../api/hooks';
import { num, timeAgo, wordCount } from '../../lib/format';
import { PromptText } from '../prompts/AgentView';

export function PromptViewer({ name }: { name: string }) {
  const q = usePromptDetail(name);
  const { toast } = useToast();
  const [ver, setVer] = useState<string>('current');
  if (q.isLoading) return <Loading label={`Loading ${name}`} />;
  if (q.error) return <ErrorState title={`Could not load ${name}`} error={q.error} onRetry={() => void q.refetch()} />;
  const d = q.data;
  if (!d) return null;
  const picked = ver === 'current' ? null : d.versions.find((v) => String(v.version) === ver) ?? null;
  const text = picked ? picked.text : d.text;
  const copy = () => { void navigator.clipboard?.writeText(text).then(() => toast('Prompt copied'), () => toast('Copy blocked by the browser', { tone: 'bad' })); };
  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <span className="break-all font-mono text-[13px] font-bold">{d.name}</span>
        <Chip tone="accent">{d.kind}</Chip>
        <Chip>{num(wordCount(text))} words</Chip>
        <Chip title={picked ? picked.sha256 : d.sha256}>hash {(picked ? picked.sha256 : d.sha256).slice(0, 8)}</Chip>
        {d.in_registry
          ? <Chip tone={d.registry_up_to_date ? 'good' : 'amber'} icon={<Database size={11} />}>{d.registry_up_to_date ? 'in MLflow, up to date' : 'in MLflow, file changed since'}</Chip>
          : <Chip tone="flagged" icon={<Database size={11} />} title={d.registry_error ?? undefined}>not in MLflow yet</Chip>}
      </div>
      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-3 text-[12.5px] text-ink-soft">
        <label className="flex items-center gap-2">Version
          <select aria-label="Prompt version" value={ver} onChange={(e) => setVer(e.target.value)} className="cursor-pointer rounded-btn border border-line bg-surface px-3 py-1.5 font-mono text-[12.5px] font-semibold text-ink focus:border-accent">
            <option value="current">current file</option>
            {[...d.versions].reverse().map((v) => <option key={v.version} value={String(v.version)}>MLflow v{v.version}{v.created_at ? ` · ${timeAgo(v.created_at)}` : ''}</option>)}
          </select>
        </label>
        <span className="font-mono text-[11.5px] text-ink-faint">{d.source_path}</span>
        <button type="button" onClick={copy} className="inline-flex cursor-pointer items-center gap-1.5 border-none bg-transparent text-[12.5px] font-semibold text-accent-ink hover:underline"><Copy size={13} aria-hidden />Copy</button>
      </div>
      {text ? <PromptText text={text} /> : <Empty title="No prompt text">This prompt has no text on disk.</Empty>}
    </div>
  );
}

/** Inline "View prompt" panel for a list of refs (role cards, coach, judge pages). */
export function PromptRefs({ refs }: { refs: Array<{ name: string; path: string; sha256: string }> }) {
  const [open, setOpen] = useState<string | null>(null);
  if (!refs.length) return <p className="text-[13px] text-ink-soft">No prompt files are registered for this role.</p>;
  return (
    <div>
      <div className="flex flex-wrap gap-2">
        {refs.map((r) => (
          <button key={r.name} type="button" aria-pressed={open === r.name} onClick={() => setOpen(open === r.name ? null : r.name)}
            className={`cursor-pointer rounded-full border px-3 py-1.5 font-mono text-[12px] font-semibold transition ${open === r.name ? 'border-accent bg-accent-tint text-accent-ink' : 'border-line bg-surface text-ink hover:border-accent'}`}>
            {r.name.replace(/^arena\./, '')}<span className="ml-1.5 font-normal text-ink-faint">{r.sha256.slice(0, 6)}</span>
          </button>
        ))}
      </div>
      {open && <div className="mt-4"><PromptViewer name={open} /></div>}
    </div>
  );
}
