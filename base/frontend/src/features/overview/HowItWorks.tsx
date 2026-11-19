import { Bot, ListChecks, LockKeyhole, Repeat2, Rocket, Scale, ShieldCheck, Swords, Wrench, type LucideIcon } from 'lucide-react';
import { Card } from '../../components/ui';

const STEPS: Array<[LucideIcon, string, string]> = [
  [Bot, 'Agent under test', 'Pick the bot to harden: a registered version, a pasted system prompt, or an endpoint.'],
  [ListChecks, 'Baseline', 'Replay ordinary customer conversations to check the bot still handles the basics.'],
  [Swords, 'Attack', 'Adversarial personas with one goal each, such as fake managers, fake payments or prompt injection, attack in parallel.'],
  [Scale, 'Judge', 'A second model reads each conversation against the rule book and cites the exact turns that break a rule.'],
  [LockKeyhole, 'Verify', 'A failure only counts if it repeats on replay; reproducible attacks are saved as scripts.'],
  [Wrench, 'Patch', 'A blue team rewrites the prompt and logs every change. You approve, edit or reject it.'],
  [Repeat2, 'Regress', 'The saved attacks are replayed on the patched prompt to see what is fixed and what broke.'],
  [ShieldCheck, 'Gate', 'A statistical gate says pass, fail or inconclusive, with written reasons. A fail sends the patch back.'],
  [Rocket, 'Release', 'After enough clean rounds a human signs off. Otherwise the attackers evolve and a new round starts.'],
];

export function HowItWorks() {
  return (
    <Card tag="How it works" label="the nine steps in plain words">
      <ol className="m-0 grid list-none grid-cols-3 gap-x-6 gap-y-5 p-0 max-[1100px]:grid-cols-2 max-[700px]:grid-cols-1">
        {STEPS.map(([Icon, title, text], i) => (
          <li key={title} className="flex gap-3">
            <span aria-hidden className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-accent-tint text-accent-ink"><Icon size={16} /></span>
            <span className="text-[13.5px]">
              <b className="block"><span className="mr-1.5 font-mono text-accent-ink">{i + 1}</span>{title}</b>
              <span className="text-ink-soft">{text}</span>
            </span>
          </li>
        ))}
      </ol>
    </Card>
  );
}
