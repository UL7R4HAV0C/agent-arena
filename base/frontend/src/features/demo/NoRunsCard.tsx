import { useNavigate } from 'react-router-dom';
import { CirclePlus, FlaskConical } from 'lucide-react';
import { Button, Card } from '../../components/ui';
import { enterDemo, isDemo } from './store';

/** First load on an empty database: offer the recorded demo run, or starting a real one (which needs keys or fake mode). */
export function NoRunsCard() {
  const nav = useNavigate();
  if (isDemo()) return null;
  return (
    <Card tag="No runs yet" tagTone="accent" label="this database is empty">
      <div className="flex flex-wrap items-center gap-6">
        <p className="m-0 min-w-[260px] flex-1 text-[14px] leading-relaxed text-ink-soft">
          Nothing has been run on this install yet. You can <b className="text-ink">watch a recorded run</b> (a real 10-persona run, replayable offline, no API keys needed), or start your own.
          A real run needs LLM API keys in <code className="font-mono text-[12.5px]">.env</code>; without keys the backend runs in <b className="text-ink">fake mode</b>, which uses scripted answers (good for checking the plumbing, not for real findings).
        </p>
        <div className="flex flex-wrap gap-2.5">
          <Button variant="primary" icon={<FlaskConical size={16} />} onClick={() => enterDemo()}>Watch the demo run</Button>
          <Button icon={<CirclePlus size={16} />} onClick={() => nav('/new')}>Start a run</Button>
        </div>
      </div>
    </Card>
  );
}
