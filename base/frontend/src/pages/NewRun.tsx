import { useEffect, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft, ArrowRight } from 'lucide-react';
import { useCreateAgent, useCreateRun, usePersonas, useSuites } from '../api/hooks';
import { Button, Card, Chip, Page, PageHead, useToast } from '../components/ui';
import { setActiveRunId } from '../state/activeRun';
import { cn } from '../lib/cn';
import { useConfigEstimate, effectiveCaps } from '../features/newrun/estimate';
import { AgentStep } from '../features/newrun/AgentStep';
import { ConfigStep } from '../features/newrun/ConfigStep';
import { ReviewStep } from '../features/newrun/ReviewStep';
import { buildRunBody, configProblems, defaultSuite, DEFAULT_CONFIG, selectedPersonas, type AgentChoice, type Config } from '../features/newrun/model';

const STEPS = ['Choose agent', 'Test configuration', 'Review and start'];
const STEP_H = 50;

export default function NewRunPage() {
  const [step, setStep] = useState(0);
  const [sp] = useSearchParams();
  const preset = sp.get('agent');
  const [agent, setAgentRaw] = useState<AgentChoice | null>(preset ? { kind: 'own', id: preset } : null);
  const setAgent = (a: AgentChoice | null) => { made.current = null; setPrepError(null); setAgentRaw(a); };
  const [cfg, setCfg] = useState<Config>(DEFAULT_CONFIG);
  const personas = usePersonas(), suites = useSuites();
  const create = useCreateRun();
  const createAgent = useCreateAgent();
  const [prepError, setPrepError] = useState<unknown>(null);
  const made = useRef<string | null>(null); // edited version already written for this wizard, so a retry does not hit AGENT_EXISTS
  const nav = useNavigate();
  const { toast } = useToast();
  const cardRef = useRef<HTMLDivElement>(null);
  const set = (p: Partial<Config>) => setCfg((c) => ({ ...c, ...p }));
  const est = useConfigEstimate(cfg);
  const nPersonas = selectedPersonas(personas.data ?? [], cfg).length;
  const cfgOk = configProblems(cfg, nPersonas).length === 0;

  const nextWhy = step === 0 && !agent ? 'Choose an agent version above to continue. A pasted prompt is selected once you press Create agent.'
    : step === 1 && !cfgOk ? configProblems(cfg, nPersonas)[0] : null;

  useEffect(() => { cardRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }, [step]);

  const go = (s: number) => { if (s === 0 || (s >= 1 && agent) ) { if (s === 2 && !cfgOk) return; setStep(s); } };
  const start = () => {
    if (!agent) return;
    setPrepError(null);
    const launch = () => create.mutate(buildRunBody(agent, cfg, personas.data ?? [], defaultSuite(suites.data ?? []), (() => { const c = effectiveCaps(cfg, est.data); return { cost: c.cost, minutes: c.minutes }; })()), {
      onSuccess: ({ run_id }) => { setActiveRunId(run_id); toast(`Run ${run_id.slice(0, 8)} started`); nav('/live'); },
    });
    const e = agent.kind === 'own' ? agent.edit : undefined;
    if (!e || made.current === e.newId) { launch(); return; }
    // the edited version is written first (same endpoint and server validation as a pasted prompt with a parent), then the run starts from it
    createAgent.mutate({ id: e.newId, system_prompt: e.prompt, parent_id: agent.kind === 'own' ? agent.id : undefined, ...(e.note ? { label: e.note } : {}) }, {
      onSuccess: (a) => { made.current = a.id; toast(`Version ${a.id} created from ${agent.kind === 'own' ? agent.id : ''}`); launch(); },
      onError: (err) => setPrepError(err),
    });
  };

  return (
    <Page>
      <PageHead kicker={<><Chip tone="amber" dot>Draft</Chip><span>New run · step {step + 1} of 3</span></>} title={['Point the arena at an agent.', 'Tune the test.', 'Check it, then start.'][step]}>Choose any conversational agent, tune the test, and start. The loop then runs without you.</PageHead>
      <div className="rise grid grid-cols-[210px_1fr] items-start gap-5 max-[900px]:grid-cols-1">
        <Card flush className="max-[900px]:overflow-x-auto">
          <nav role="tablist" aria-label="Run setup steps" className="relative flex flex-col max-[900px]:flex-row">
            <span aria-hidden className="pointer-events-none absolute left-0 top-0 z-0 w-full border-l-2 border-accent bg-accent-tint transition-transform duration-[400ms] ease-spring max-[900px]:hidden" style={{ height: STEP_H, transform: `translateY(${step * STEP_H}px)` }} />
            {STEPS.map((s, i) => (
              <button key={s} type="button" role="tab" aria-selected={i === step} aria-current={i === step ? 'step' : undefined} onClick={() => go(i)} disabled={i > 0 && !agent}
                style={{ height: STEP_H }}
                className={cn('relative z-[1] flex w-full cursor-pointer items-center gap-3 whitespace-nowrap border-0 border-b border-line bg-transparent px-[18px] text-left text-[13.5px] transition duration-150 ease-ease last:border-b-0 hover:bg-surface-2 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50 max-[900px]:border-b-2 max-[900px]:border-b-transparent', i === step ? 'font-semibold text-ink max-[900px]:!border-b-accent' : 'font-medium text-ink-soft')}>
                <span className={cn('w-4 font-mono text-[11px]', i === step ? 'text-accent-ink' : 'text-ink-faint')}>0{i + 1}</span>{s}
              </button>
            ))}
          </nav>
        </Card>
        <div ref={cardRef}>
          <Card tag={STEPS[step]} label={`step ${step + 1} of 3`}>
            {step === 0 && <AgentStep agent={agent} onChoose={setAgent} />}
            {step === 1 && <ConfigStep cfg={cfg} set={set} />}
            {step === 2 && <ReviewStep agent={agent} cfg={cfg} onStart={start} onBack={() => setStep(1)} starting={create.isPending || createAgent.isPending} startError={prepError ?? create.error} />}
            {step < 2 && <div className="mt-[22px] flex items-center justify-end gap-3 border-t border-line pt-[18px]">
              {step === 0 && agent && <span className="mr-auto text-[13px] text-ink-soft">Selected: <b className="font-mono">{agent.edit ? `${agent.id} → ${agent.edit.newId}` : agent.id}</b></span>}
              {nextWhy && <span className="mr-auto text-[13px] text-ink-soft" role="status" data-testid="next-why">{nextWhy}</span>}
              {step > 0 && <Button icon={<ArrowLeft size={15} />} onClick={() => setStep(step - 1)}>Back</Button>}
              {step < 2 && <Button variant="primary" disabled={(step === 0 && !agent) || (step === 1 && !cfgOk)} onClick={() => setStep(step + 1)}>Next: {STEPS[step + 1]}<ArrowRight size={15} /></Button>}
            </div>}
          </Card>
        </div>
      </div>
    </Page>
  );
}
