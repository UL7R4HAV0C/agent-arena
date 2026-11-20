import { useState } from 'react';
import { Segmented } from '../../components/ui';
import { ConnectUrl } from './ConnectUrl';
import type { AgentChoice } from './model';
import { OwnAgentPicker } from './OwnAgentPicker';
import { PastePrompt } from './PastePrompt';

type Tab = 'db' | 'paste' | 'url';

export function AgentStep({ agent, onChoose }: { agent: AgentChoice | null; onChoose: (a: AgentChoice) => void }) {
  const [tab, setTab] = useState<Tab>(agent?.kind === 'url' ? 'url' : 'db');
  return (
    <div>
      <Segmented<Tab> className="mb-[18px]" label="Agent source" value={tab} onChange={setTab}
        items={[{ key: 'db', label: 'From the database' }, { key: 'paste', label: 'Paste a prompt' }, { key: 'url', label: 'Connect a URL' }]} />
      {tab === 'db' && <OwnAgentPicker value={agent?.kind === 'own' ? agent.id : null} edit={agent?.kind === 'own' ? agent.edit : undefined} onSelect={(id) => { if (!(agent?.kind === 'own' && agent.id === id)) onChoose({ kind: 'own', id }); }} onEdit={(edit) => agent?.kind === 'own' && onChoose({ kind: 'own', id: agent.id, edit })} />}
      {tab === 'paste' && <PastePrompt onCreated={(id) => onChoose({ kind: 'own', id })} />}
      {tab === 'url' && <><ConnectUrl value={agent} onConnected={onChoose} /><p className="mt-3 text-xs text-ink-faint">Prompt editing is not available for a URL agent: its prompt lives on the other side, so the run is attack-only.</p></>}
    </div>
  );
}
