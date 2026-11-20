import type { ReactNode } from 'react';
import { TriangleAlert } from 'lucide-react';
import { useSuites } from '../../api/hooks';
import { Banner, ErrorState, Loading, Segmented, Switch } from '../../components/ui';
import { cn } from '../../lib/cn';
import { estimateLine, useConfigEstimate } from './estimate';
import { Field, inputCls, NumField, SwitchRow } from './fields';
import { PersonaPicker } from './PersonaPicker';
import { defaultSuite, runSuites, type Config } from './model';

function Section({ title, desc, children }: { title: string; desc: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="mb-6 border-t border-line pt-5">
      <h3 className="m-0 text-[15px] font-bold">{title}</h3>
      <p className="m-0 mb-4 mt-0.5 text-[12.5px] text-ink-soft">{desc}</p>
      {children}
    </section>
  );
}

export function ConfigStep({ cfg, set }: { cfg: Config; set: (p: Partial<Config>) => void }) {
  const suites = useSuites();
  const est = useConfigEstimate(cfg);
  const e = est.data;
  const suiteList = runSuites(suites.data ?? []);
  const suiteId = cfg.suiteId || defaultSuite(suites.data ?? []);
  const suite = suiteList.find((s) => s.id === suiteId);
  const costOn = e ? e.cost_configured : true;
  const costShown = cfg.maxCost ?? (e?.cost_configured && e.suggested_max_cost_usd != null ? String(e.suggested_max_cost_usd) : '');
  const minShown = cfg.maxMinutes ?? (e?.suggested_max_minutes != null ? String(e.suggested_max_minutes) : '');
  const overCost = e?.cost_configured && e.estimated_cost_usd && costShown !== '' && Number(costShown) < e.estimated_cost_usd.typical;
  const overTime = e?.estimated_minutes && minShown !== '' && Number(minShown) < e.estimated_minutes.typical;

  const estimate = (
    <div className="mt-1 rounded-xl border border-line bg-surface-2 px-[18px] py-3.5 text-[13.5px]" aria-live="polite" data-testid="estimate-line">
      {!est.valid ? <span className="text-ink-soft">Choose at least one persona and valid rounds and attempts to see an estimate.</span>
        : e ? <span className={cn('text-ink', est.loading && 'opacity-60')}>{estimateLine(e)}</span>
        : est.unavailable ? <span className="text-ink-soft">No estimate available from the server right now. The server's own default limits apply if you leave the caps as they are.</span>
        : <span className="text-ink-soft">Working out an estimate...</span>}
      {(overCost || overTime) && <div className="mt-1.5 text-xs text-flagged">{overCost && overTime ? 'Both limits are below the typical estimate' : overCost ? 'The cost limit is below the typical estimate' : 'The time limit is below the typical estimate'}: the run will probably stop before it finishes.</div>}
    </div>
  );

  return (
    <div>
      <PersonaPicker cfg={cfg} set={set} />

      <Section title="Run size" desc="How much attacking this run does.">
        <div className="grid grid-cols-3 gap-[18px] max-[900px]:grid-cols-2 max-[700px]:grid-cols-1">
          <NumField label="Rounds" min={1} max={10} value={cfg.rounds} onChange={(v) => set({ rounds: v })} hint="One round is a full cycle: every persona attacks, the failures are judged and verified, then the blue team patches the prompt. The next round attacks the patched agent. Example: 3 rounds means the agent gets patched and re-attacked up to three times." />
          <NumField label="Attempts per round" min={1} max={5} value={cfg.attempts} onChange={(v) => set({ attempts: v })} hint={'How many times the patcher may try to fix the round\'s failures if its patch does not pass the checks. Example: 2 means a failed first patch gets one more try before the round moves on.'} />
          <NumField label="Parallel conversations" min={1} max={10} value={cfg.parallel} onChange={(v) => set({ parallel: v })} hint="How many attacker conversations run at the same moment. More is faster but sends model requests in bigger bursts. Example: 10 with 10 personas runs them all together; 2 runs them in five waves." />
        </div>
      </Section>

      <Section title="Safety limits" desc="Set before each run. Whichever is reached first, the run stops by itself.">
        <div className="grid grid-cols-2 gap-[18px] max-[700px]:grid-cols-1">
          {costOn && <NumField label="Max cost (USD)" min={0.01} max={100_000} step={0.5} value={costShown} placeholder="server default" onChange={(v) => set({ maxCost: v })} hint="The run stops by itself when it has spent this much." />}
          <NumField label="Max time (minutes)" min={1} max={1_440} step={5} value={minShown} placeholder="server default" onChange={(v) => set({ maxMinutes: v })} hint="The run stops by itself when it has run this long." />
        </div>
        {!costOn && <p className="m-0 mb-3 text-[12.5px] text-ink-soft">Cost is not configured on this server (model prices are not set), so there is no dollar limit. Only the time limit applies.</p>}
        {estimate}
        <details className="mt-3 rounded-xl border border-line px-4 py-2.5">
          <summary className="cursor-pointer text-[13px] font-semibold text-ink-soft">Advanced</summary>
          <div className="mt-3 max-w-[360px]">
            <NumField label="Arena call cap" min={1} max={1_000_000} step={100} optional value={cfg.maxCalls} placeholder="server-sized" onChange={(v) => set({ maxCalls: v })} hint="Raw ceiling on the attack-conversation model calls. Leave empty: the server sizes it for the personas and rounds you chose. Judge, evaluation and patch calls are not counted here." />
          </div>
        </details>
      </Section>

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
    </div>
  );
}
