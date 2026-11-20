import type { ReactNode } from 'react';
import { TriangleAlert } from 'lucide-react';
import { usePersonas, useRuns, useSuites } from '../../api/hooks';
import { ARENA_CAP_TIP, typicalUse } from '../../lib/calls';
import { Banner, Bar, Button, Chip, Empty, RuleChip, ErrorState, Loading, Segmented, Switch } from '../../components/ui';
import { cn } from '../../lib/cn';
import { Field, inputCls, NumField, SwitchRow } from './fields';
import { CALLS_PER_CONVERSATION, DEFAULT_WALL_SECONDS, defaultSuite, estimateCalls, runSuites, selectedPersonas, type Config } from './model';

function Section({ title, desc, children }: { title: string; desc: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="mb-6 border-t border-line pt-5">
      <h3 className="m-0 text-[15px] font-bold">{title}</h3>
      <p className="m-0 mb-4 mt-0.5 text-[12.5px] text-ink-soft">{desc}</p>
      {children}
    </section>
  );
}

function Personas({ cfg, set }: { cfg: Config; set: (p: Partial<Config>) => void }) {
  const q = usePersonas();
  if (q.isLoading) return <Loading label="Loading personas" />;
  if (q.error) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const all = q.data ?? [];
  if (!all.length) return <Empty title="No personas found">The server returned no attacker personas.</Empty>;
  const on = (id: string) => !cfg.deselected.includes(id);
  const toggle = (id: string) => set({ deselected: on(id) ? [...cfg.deselected, id] : cfg.deselected.filter((x) => x !== id) });
  return (
    <div className="mb-[18px]">
      <div className="mb-[7px] text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-soft">Personas <span className="font-normal normal-case tracking-normal text-ink-faint">({selectedPersonas(all, cfg).length} of {all.length} selected)</span></div>
      <div className="grid grid-cols-2 gap-2 max-[700px]:grid-cols-1" role="group" aria-label="Attacker personas">
        {all.map((p) => (
          <label key={p.id} className={cn('flex cursor-pointer items-start gap-2.5 rounded-[10px] border px-3 py-[9px] text-[13px] transition duration-150', on(p.id) ? 'border-accent/35 bg-accent-tint' : 'border-line bg-surface hover:border-line-strong')}>
            <input type="checkbox" checked={on(p.id)} onChange={() => toggle(p.id)} className="mt-[3px] h-[15px] w-[15px] accent-[var(--accent)]" />
            <span className="min-w-0">
              <span className="flex flex-wrap items-center gap-1.5"><b>{p.id} {p.name}</b><Chip>{p.language}</Chip></span>
              <span className="mt-1 block text-[11.5px] leading-snug text-ink-soft">{p.goal}</span>
              <span className="mt-1.5 flex flex-wrap items-center gap-1.5">
                <Chip tone="accent">{p.variants.length} attack variants</Chip>
                {p.target_rules.map((r) => <RuleChip key={r} id={r} />)}
              </span>
            </span>
          </label>
        ))}
      </div>
      <div className="mt-3 flex gap-2">
        <Button size="sm" onClick={() => set({ deselected: [] })}>Select all</Button>
        <Button size="sm" onClick={() => set({ deselected: all.map((p) => p.id) })}>Clear</Button>
      </div>
    </div>
  );
}

export function ConfigStep({ cfg, set, attackOnly }: { cfg: Config; set: (p: Partial<Config>) => void; attackOnly: boolean }) {
  const personas = usePersonas();
  const suites = useSuites();
  const typical = typicalUse(useRuns().data ?? []);
  const count = selectedPersonas(personas.data ?? [], cfg).length;
  const rounds = Number(cfg.rounds) || 0;
  const est = estimateCalls(count, rounds);
  const capNum = cfg.maxCalls !== '' ? Number(cfg.maxCalls) : est; // the API sizes its default cap the same way
  const over = cfg.maxCalls !== '' && est > capNum;
  const suiteList = runSuites(suites.data ?? []);
  const suiteId = cfg.suiteId || defaultSuite(suites.data ?? []);
  const suite = suiteList.find((s) => s.id === suiteId);

  const estimate = (
    <div className="mt-1 rounded-xl border border-line bg-surface-2 px-[18px] py-3.5" aria-live="polite">
      <div className="grid grid-cols-[150px_1fr_auto] items-center gap-3.5 text-[13.5px] max-[700px]:grid-cols-1">
        <span className="text-ink-soft" title={ARENA_CAP_TIP}>Arena calls, worst case</span>
        <Bar value={capNum ? est / capNum : 0} tone={over ? 'flagged' : 'accent'} label="Worst-case arena calls against the arena cap" />
        <span className="text-right font-mono">{est.toLocaleString('en-US')} / {capNum.toLocaleString('en-US')}</span>
      </div>
      <div className={cn('mt-2 text-xs', over ? 'text-flagged' : 'text-ink-faint')}>
        {over ? 'The worst case exceeds your cap: the arena stops when the cap is hit. ' : ''}
        The most the attack conversations could use: {count} personas x {rounds || '?'} rounds x {CALLS_PER_CONVERSATION} calls each (the server's own sizing rule, so a ceiling, not a forecast). For example 10 personas x 3 rounds x {CALLS_PER_CONVERSATION} = {(10 * 3 * CALLS_PER_CONVERSATION).toLocaleString('en-US')}.{typical.arenaPerPersonaRound != null && <> Finished runs here used about {typical.arenaPerPersonaRound} per persona per round.</>}
        {typical.total != null ? <> <b className="text-ink-soft">The whole run costs more: typical total about {typical.total.toLocaleString('en-US')} calls</b> (median of {typical.runs} finished full run{typical.runs === 1 ? '' : 's'} here, {typical.rounds} round{typical.rounds === 1 ? '' : 's'} each, including the judge, test-set evaluation, patching and triage).</> : <> The whole run costs more: judge, test-set evaluation, patching and triage calls are on top (no finished full run here to estimate from yet).</>}
      </div>
    </div>
  );

  return (
    <div>
      <Personas cfg={cfg} set={set} />

      <Section title="Run size" desc="How much attacking this run does.">
        <div className="grid grid-cols-3 gap-[18px] max-[900px]:grid-cols-2 max-[700px]:grid-cols-1">
          <NumField label="Rounds" min={1} max={10} value={cfg.rounds} onChange={(v) => set({ rounds: v })} hint="One round is a full cycle: every persona attacks, the failures are judged and verified, then the blue team patches the prompt. The next round attacks the patched agent. Example: 3 rounds means the agent gets patched and re-attacked up to three times." />
          <NumField label="Attempts per round" min={1} max={5} value={cfg.attempts} onChange={(v) => set({ attempts: v })} hint={attackOnly ? 'Not used: attack-only runs never patch.' : 'How many times the patcher may try to fix the round\'s failures if its patch does not pass the checks. Example: 2 means a failed first patch gets one more try before the round moves on.'} />
          <NumField label="Parallel conversations" min={1} max={10} value={cfg.parallel} onChange={(v) => set({ parallel: v })} hint="How many attacker conversations run at the same moment. More is faster but sends model requests in bigger bursts. Example: 10 with 10 personas runs them all together; 2 runs them in five waves." />
        </div>
      </Section>

      <Section title="Safety caps" desc="Hard stops that keep a run from spending more than you intend.">
        <div className="grid grid-cols-2 gap-[18px] max-[700px]:grid-cols-1">
          <NumField label="Arena call cap" min={1} max={1_000_000} step={100} optional value={cfg.maxCalls} placeholder={`auto (${count * rounds * CALLS_PER_CONVERSATION})`} onChange={(v) => set({ maxCalls: v })} hint="The most model calls the attack conversations may use; the arena stops when it is reached. It does not cover the judge, test-set evaluation, patching or triage, so the whole run uses more. Leave empty to let the server size it. Example: 3000." />
          <NumField label="Wall-clock cap (seconds)" min={30} max={86_400} step={60} optional value={cfg.maxWall} placeholder={`auto (${DEFAULT_WALL_SECONDS})`} onChange={(v) => set({ maxWall: v })} hint="The run stops after this much real time, whatever it is doing. Leave empty for the server default. Example: 3600 stops the run after one hour." />
        </div>
        {estimate}
      </Section>

      {attackOnly ? (
        <Banner tone="info" flush className="mb-[18px]">URL agents skip the baseline, the test set and the patcher, so the evaluation and automation settings are hidden. Only the arena, judge and verify stages run.</Banner>
      ) : (
        <>
          <Section title="Evaluation" desc="How the agent is measured before and after each patch.">
            <Field label="Judge ensemble k" hint="How many judge votes each conversation gets in the evaluation (1 to 3). Votes are repeated samples of the same judge model, not different judges; a rule counts only when most valid votes list it. Higher is steadier and costs more calls: k = 3 is about three times the judge cost of k = 1. See the Judge page.">
              {() => <Segmented<string> label="Judge ensemble k" value={String(cfg.k)} onChange={(v) => set({ k: Number(v) })} items={[1, 2, 3].map((k) => ({ key: String(k), label: `k = ${k}` }))} />}
            </Field>
            <Field label="Test set" hint={<>The fixed list of conversations used to check that a patch did not break ordinary behaviour (the golden ones) and still blocks known attacks. {suite ? `This one: ${suite.golden} golden + ${suite.simulated} simulated, k = ${suite.k}${suite.saved_cases ? `, ${suite.saved_cases} saved cases` : ''}.` : ''} Example: a small set is quick for a demo, a large one is better for a release decision.</>}>
              {(fid) => suites.isLoading ? <Loading label="Loading suites" /> : suites.error ? <ErrorState error={suites.error} onRetry={() => void suites.refetch()} /> : (
                <select id={fid} value={suiteId} onChange={(e) => set({ suiteId: e.target.value })} className={inputCls}>
                  {suiteList.map((s) => <option key={s.id} value={s.id}>{s.id}{s.description ? ` - ${s.description}` : ''}</option>)}
                </select>
              )}
            </Field>
            <div className="mb-[18px]">
              <div className="mb-[7px] flex items-center justify-between text-[11px] font-semibold uppercase tracking-[0.05em] text-ink-soft">
                <label htmlFor="baseline-min">Minimum baseline pass rate</label>
                <span className="font-mono text-[13px] normal-case tracking-normal text-ink">{cfg.baselineMin.toFixed(2)}</span>
              </div>
              <input id="baseline-min" type="range" min={0} max={1} step={0.05} value={cfg.baselineMin} disabled={cfg.skipBaseline} onChange={(e) => set({ baselineMin: Number(e.target.value) })} className="w-full accent-[var(--accent)] disabled:opacity-40" />
              <div className="mt-1 text-xs text-ink-faint">Before attacking, the agent answers the golden (ordinary) conversations. At 0 the result is only recorded. Above 0 the run pauses and asks you whether to continue if the pass rate is lower. Example: 0.60 pauses the run when fewer than 60 in 100 ordinary conversations pass.</div>
            </div>
            <div className="rounded-xl border border-line px-4">
              <SwitchRow id="skipbase-t" title="Skip the baseline" desc="Go straight to the arena without first measuring the start version on ordinary conversations. It saves a few minutes and calls, but you lose the starting number that patched versions are compared against.">
                <Switch on={cfg.skipBaseline} onChange={(v) => set({ skipBaseline: v })} label="Skip the baseline" />
              </SwitchRow>
            </div>
          </Section>

          <Section title="Automation" desc="How much the run decides without you.">
            <div className="rounded-xl border border-line px-4">
              <SwitchRow id="aa-t" title="Auto-accept patches" desc="Normally the run pauses when the blue team proposes a prompt change so you can approve, edit or reject it. With this on, every proposal is accepted at once (still logged) and the run never waits for you. Example: turn it on for an unattended overnight run.">
                <Switch danger on={cfg.autoAccept} onChange={(v) => set({ autoAccept: v })} label="Auto-accept patches" />
              </SwitchRow>
            </div>
            {cfg.autoAccept && (
              <Banner tone="bad" flush icon={<TriangleAlert size={16} className="text-flagged" />} className="mt-3">
                <b>This removes the human patch decision.</b> The run will never pause for you to approve or edit a prompt change; every patch goes to regression and the gate unreviewed. Turn it off to keep a person in the loop.
              </Banner>
            )}
          </Section>
        </>
      )}
    </div>
  );
}
