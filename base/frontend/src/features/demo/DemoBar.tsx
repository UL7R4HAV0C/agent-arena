import { FlaskConical, LogOut } from 'lucide-react';
import { Banner, Button, Chip } from '../../components/ui';
import { exitDemo, isDemo } from './store';

/** Persistent strip while demo mode is on: says the data is recorded and read-only, and offers the way out. */
export function DemoBar() {
  if (!isDemo()) return null;
  return (
    <Banner tone="info" icon={<FlaskConical size={16} aria-hidden />} actions={<Button size="sm" icon={<LogOut size={14} />} onClick={exitDemo}>Exit demo</Button>}>
      <span className="flex flex-wrap items-center gap-2.5">
        <Chip tone="accent" dot>DEMO DATA · recorded run, no API keys needed</Chip>
        <span className="text-ink-soft">Read-only. Nothing here is live and nothing is sent to an LLM.</span>
      </span>
    </Banner>
  );
}
