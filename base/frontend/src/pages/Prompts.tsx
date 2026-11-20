import { useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Card, Chip, Page, PageHead, Segmented, Empty } from '../components/ui';
import { useAgents, useVersions, useRunSnapshot } from '../api/hooks';
import { useActiveRunId } from '../state/activeRun';
import { Lineage } from '../features/prompts/Lineage';
import { Registry } from '../features/prompts/Registry';
import { AgentView } from '../features/prompts/AgentView';
import { DiffPanel } from '../features/prompts/DiffPanel';
import { RolePrompts } from '../features/prompts/RolePrompts';
import { PersonaPanel } from '../features/prompts/PersonaPanel';
import { VersionSelect } from '../features/prompts/VersionSelect';
import { mergeVersions } from '../features/prompts/util';

type Mode = 'version' | 'diff' | 'persona';

export default function PromptsPage() {
  const agents = useAgents(), versions = useVersions();
  const { runId } = useActiveRunId();
  const run = useRunSnapshot(runId).data;
  const [mode, setMode] = useState<Mode>('version');
  const [sp] = useSearchParams();
  const [sel, setSel] = useState<string | null>(sp.get('v'));
  const [diffA, setDiffA] = useState<string | null>(null);
  const [persona, setPersona] = useState<string | null>(null);

  const nodes = useMemo(() => mergeVersions(agents.data ?? [], versions.data ?? []), [agents.data, versions.data]);
  const withPrompt = useMemo(() => nodes.filter((n) => n.inAgents).map((n) => n.id), [nodes]);
  // default selection: the active run's version, else the newest version that has a prompt
  const selected = sel ?? (run?.current_version && withPrompt.includes(run.current_version) ? run.current_version : withPrompt[withPrompt.length - 1] ?? null);
  const parent = nodes.find((n) => n.id === selected)?.parentId ?? null;
  const a = diffA ?? (parent && withPrompt.includes(parent) ? parent : withPrompt.find((i) => i !== selected) ?? selected ?? '');

  // keep a stale stored selection from sticking after the DB changes
  useEffect(() => { if (sel && withPrompt.length && !withPrompt.includes(sel)) setSel(null); }, [sel, withPrompt]);

  const pickVersion = (id: string) => { setSel(id); setDiffA(null); setMode((m) => (m === 'persona' ? 'version' : m)); };
  const scroll = () => document.getElementById('prompt-viewer')?.scrollIntoView({ behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' });

  return (
    <Page>
      <PageHead kicker={<><Chip tone="accent" dot>Registry</Chip><span>every version</span></>} title="Prompts and versions">Every agent version, how it descends from the original, and every prompt the system uses. Each one is stored in the MLflow registry with a hash, so any run is reproducible.</PageHead>
      <div className="rise space-y-5">
        <div className="grid items-start gap-5 min-[1440px]:grid-cols-2 [&>*]:min-w-0">
        <Lineage agents={agents.data} versions={versions.data} loading={agents.isLoading || versions.isLoading} error={agents.error ?? versions.error}
          onRetry={() => { void agents.refetch(); void versions.refetch(); }} selected={selected} onSelect={(id) => { pickVersion(id); scroll(); }} current={run?.current_version} start={run?.start_version} />
        <Registry picked={mode === 'persona' ? persona : selected}
          onPickAgent={(id) => { pickVersion(id); setMode('version'); scroll(); }}
          onPickPersona={(id) => { setPersona(id); setMode('persona'); scroll(); }} />
        </div>
        <div id="prompt-viewer" className="scroll-mt-40">
          <Card tag={mode === 'persona' ? 'Persona' : mode === 'diff' ? 'Compare versions' : 'Prompt viewer'} tagTone="accent" label={mode === 'persona' ? persona ?? undefined : selected ?? undefined}
            actions={<Segmented label="Viewer mode" value={mode} onChange={setMode} items={[{ key: 'version', label: 'Version' }, { key: 'diff', label: 'Compare' }, { key: 'persona', label: 'Personas' }]} />}>
            {mode === 'persona' ? <PersonaPanel id={persona} onPick={setPersona} /> : !withPrompt.length ? (
              <Empty title="No agent prompt to show">{agents.isLoading ? 'Loading.' : 'No agent version with a prompt on disk was found. Register an agent from New run.'}</Empty>
            ) : mode === 'diff' ? (
              <DiffPanel ids={withPrompt} a={a} b={selected ?? a} onA={setDiffA} onB={(id) => { setSel(id); }} />
            ) : selected && (
              <>
                <div className="mb-4 flex items-center gap-3"><span className="text-[12.5px] text-ink-soft">Version</span><VersionSelect ids={withPrompt} value={selected} onChange={pickVersion} label="Agent version" /></div>
                <AgentView id={selected} />
              </>
            )}
          </Card>
        </div>
        <RolePrompts />
      </div>
    </Page>
  );
}
