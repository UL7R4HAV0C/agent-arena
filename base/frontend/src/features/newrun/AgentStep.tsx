import { useState } from 'react';
import { Segmented } from '../../components/ui';
import type { AgentChoice } from './model';
import { OwnAgentPicker } from './OwnAgentPicker';
import { PastePrompt } from './PastePrompt';

type Tab = 'db' | 'paste';

export function AgentStep({ agent, onChoose }: { agent: AgentChoice | null; onChoose: (a: AgentChoice) => void }) {
  const [tab, setTab] = useState<Tab>('db');
  return (
    <div>
      <Segmented<Tab> className="mb-[18px]" label="Agent source" value={tab} onChange={setTab}
        items={[{ key: 'db', label: 'From the database' }, { key: 'paste', label: 'Paste a prompt' }]} />
      {tab === 'db' && <OwnAgentPicker value={agent?.id ?? null} edit={agent?.edit} onSelect={(id) => { if (agent?.id !== id) onChoose({ kind: 'own', id }); }} onEdit={(edit) => agent && onChoose({ kind: 'own', id: agent.id, edit })} />}
      {tab === 'paste' && <PastePrompt onCreated={(id) => onChoose({ kind: 'own', id })} />}
    </div>
  );
}
