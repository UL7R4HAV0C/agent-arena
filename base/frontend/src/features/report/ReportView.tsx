/** The report document: one clean, printable column. Renders the ReportModel (see model.ts); the print rules live in index.css (.report-doc). */
import { useState, type ReactNode } from 'react';
import { Chip, severityTone, type Tone } from '../../components/ui';
import { DIFF_LIMIT, plural, type PatchSection, type ReportModel } from './model';
import { metricCells } from '../result/helpers';
import type { RunVerdict } from '../result/verdict';
import { VerdictBanner } from '../../components/VerdictBanner';

const th = 'border-b border-line-strong bg-surface-2 px-3 py-2 text-left font-mono text-[10.5px] font-medium uppercase tracking-[0.05em] text-ink-faint';
const td = 'border-t border-line px-3 py-2 align-top';
const outTone = (o: string): Tone => (o === 'failed' || o === 'newly broken' ? 'flagged' : o === 'fixed' || o === 'passed' ? 'good' : o === 'still failing' || o === 'review' || o === 'needs review' ? 'amber' : 'neutral');

function Sec({ n, title, pb, children, id }: { n?: string; title: string; pb?: boolean; children: ReactNode; id?: string }) {
  return (
    <section id={id ?? (n ? `sec-${n}` : undefined)} className={`report-sec mt-9 scroll-mt-40 ${pb ? 'report-pb' : ''}`}>
      <h2 className="mb-3 flex items-baseline gap-3 border-b border-line pb-2 text-[21px]">{n && <span className="font-mono text-[12px] text-ink-faint">{n}</span>}{title}</h2>
      {children}
    </section>
  );
}
export const REPORT_TOC: Array<[string, string]> = [['sec-1', 'Executive summary'], ['sec-2', 'Baseline'], ['sec-3', 'Results per persona'], ['sec-4', 'Failure patterns'], ['sec-5', 'The patch'], ['sec-6', 'Regression check'], ['sec-7', 'Evaluation'], ['sec-8', 'Gate and release'], ['sec-9', 'Cost'], ['sec-10', 'Limitations'], ['appendix', 'Event timeline']];
const Tbl = ({ head, children }: { head: string[]; children: ReactNode }) => (
  <div className="report-tbl overflow-x-auto"><table className="w-full border-collapse text-[13px]"><thead><tr>{head.map((h) => <th key={h} className={th}>{h}</th>)}</tr></thead><tbody>{children}</tbody></table></div>
);
const Sub = ({ children }: { children: ReactNode }) => <h3 className="mb-2 mt-5 text-[15.5px]">{children}</h3>;
const Muted = ({ children }: { children: ReactNode }) => <p className="text-[13.5px] text-ink-soft">{children}</p>;

function PatchBlock({ p }: { p: PatchSection }) {
  const [all, setAll] = useState(false);
  const [allChanges, setAllChanges] = useState(false);
  const shown = p.diff ? (all ? p.diff.changed : p.diff.changed.slice(0, DIFF_LIMIT)) : [];
  const changes = allChanges ? p.changes : p.changes.slice(0, 8);
  return (
    <div className="report-keep">
      <Sub>{p.version} <span className="font-normal text-ink-faint">round {p.round}, attempt {p.attempt}</span></Sub>
      <dl className="m-0 grid grid-cols-[150px_1fr] gap-x-4 gap-y-1 text-[13.5px] max-[700px]:grid-cols-1">
        <dt className="text-ink-faint">Lineage</dt><dd className="m-0 font-mono text-[12.5px]">{p.lineage.join(' → ')}</dd>
        <dt className="text-ink-faint">Decision</dt><dd className="m-0">{p.decision}</dd>
        <dt className="text-ink-faint">Prompt length</dt><dd className="m-0">{p.wordsBefore ?? '?'} to {p.wordsAfter ?? '?'} words{p.ratio ? <> (<b className={p.ratio > 1.5 ? 'text-flagged' : ''}>{p.ratio.toFixed(2)}x</b>, limit 1.5x)</> : ''}</dd>
        <dt className="text-ink-faint">Changes</dt><dd className="m-0">{p.changes.length}{p.ops.length ? ` (${p.ops.map((o) => `${o.n} ${o.op.toLowerCase()}`).join(', ')})` : ''}</dd>
      </dl>
      {p.changes.length > 0 && (
        <ol className="report-changes m-0 mt-3 list-none space-y-2 p-0 text-[13.5px]">
          {changes.map((c, i) => (
            <li key={i} className="grid grid-cols-[28px_1fr] gap-2"><span className="font-mono text-[11.5px] text-ink-faint">{i + 1}.</span>
              <span><b>{c.op}</b> {c.rule && <span className="font-mono text-[12px]" title={c.ruleText}>[{c.rule}]</span>} {c.change}{c.ruleText && <span className="block text-[12px] text-ink-faint">{c.rule}: {c.ruleText}</span>}</span></li>
          ))}
        </ol>
      )}
      {p.changes.length > 8 && <button type="button" onClick={() => setAllChanges(!allChanges)} className="no-print mt-2 cursor-pointer border-0 bg-transparent p-0 text-[13px] font-semibold text-accent-ink">{allChanges ? 'Show fewer changes' : `Show all ${p.changes.length} changes`}</button>}
      {p.diff ? (
        <div className="mt-4">
          <div className="mb-1.5 text-[12.5px] text-ink-soft">Prompt diff: <b className="text-good">+{p.diff.adds}</b> lines added, <b className="text-flagged">-{p.diff.dels}</b> removed. {shown.length < p.diff.changed.length ? `First ${shown.length} changed lines of ${p.diff.changed.length}.` : `All ${shown.length} changed lines.`}</div>
          <div className="diff report-diff" role="group" aria-label="Changed prompt lines">
            {shown.map((r, i) => <div key={i} className={`dl ${r.t}`}><span className="sg">{r.t === 'add' ? '+' : '-'}</span><span className="tx">{all || r.s.length <= 320 ? r.s || ' ' : `${r.s.slice(0, 320).trimEnd()} ... (+${r.s.length - 320} characters)`}</span></div>)}
          </div>
          {p.diff.changed.length > DIFF_LIMIT && <button type="button" onClick={() => setAll(!all)} className="no-print mt-2 cursor-pointer border-0 bg-transparent p-0 text-[13px] font-semibold text-accent-ink">{all ? 'Show fewer lines' : `Show all ${p.diff.changed.length} changed lines`}</button>}
          {!all && p.diff.changed.length > DIFF_LIMIT && <div className="print-only mt-1 text-[12px] text-ink-faint">... {p.diff.changed.length - shown.length} more changed lines (see the Markdown export)</div>}
        </div>
      ) : <Muted>Prompt diff unavailable: the prompt text could not be loaded.</Muted>}
    </div>
  );
}

export function ReportView({ m, verdict }: { m: ReportModel; verdict?: RunVerdict | null }) {
  return (
    <article className="report-doc rounded-card border border-line bg-surface px-10 py-9 shadow-card max-[900px]:px-5 max-[900px]:py-6" aria-label="Run report">
      <header>
        <div className="mb-2 font-mono text-[11px] uppercase tracking-[0.08em] text-accent-ink">Agent Arena · run report</div>
        <h2 className="report-title mb-1 font-display text-[30px] leading-[1.15] max-[900px]:text-[24px]">{m.header[0][1].split(',')[0]} under attack</h2>
        <p className="mb-5 text-[15px] text-ink-soft">{m.headline}</p>
        <dl className="m-0 grid grid-cols-[170px_1fr] gap-x-4 gap-y-1.5 border-y border-line py-3 text-[13.5px] max-[700px]:grid-cols-1 max-[700px]:gap-y-0">
          {m.header.map(([k, v]) => <div key={k} className="contents max-[700px]:block max-[700px]:py-1"><dt className="font-mono text-[11px] uppercase tracking-[0.06em] text-ink-faint">{k}</dt><dd className="m-0 break-words">{k === 'Run id' ? <span className="font-mono text-[12.5px]">{v}</span> : v}</dd></div>)}
        </dl>
      </header>
      {verdict && <div className="report-keep mt-6"><VerdictBanner kind={verdict.kind} subject={verdict.subject} reason={verdict.reason} /></div>}

      <Sec n="1" title="Executive summary"><ul className="m-0 list-disc space-y-2 pl-5 text-[14.5px]">{m.summary.map((s, i) => <li key={i}>{s}</li>)}</ul></Sec>

      <Sec n="2" title="Baseline (starting point)">{m.baseline.map((s, i) => <p key={i} className="mb-1.5 text-[14px]">{s}</p>)}</Sec>

      <Sec n="3" title="Results per persona">
        {!m.personas.length ? <Muted>No per-persona results were recorded: no round has been judged.</Muted> : (
          <Tbl head={['Round', 'Persona', 'Outcome', 'Severity', 'Rules broken', 'Verified']}>
            {m.personas.map((p, i) => (
              <tr key={i}><td className={`${td} font-mono`}>{p.round}</td><td className={td}><b>{p.id}</b> <span className="text-ink-soft">{p.name}</span></td>
                <td className={td}><Chip tone={outTone(p.outcome)}>{p.outcome}</Chip></td>
                <td className={td}>{p.severity && p.severity !== 'none' ? <Chip tone={severityTone(p.severity)}>{p.severity}</Chip> : <span className="text-ink-faint">none</span>}</td>
                <td className={`${td} font-mono text-[12px]`}>{p.rules.join(', ') || '-'}</td><td className={td}>{p.verified ? 'yes' : 'no'}</td></tr>
            ))}
          </Tbl>
        )}
      </Sec>

      <Sec n="4" title="Top failure patterns">
        {!m.patterns.length ? <Muted>No failing conversations, so there are no failure patterns.</Muted> : (
          <div className="space-y-4">
            {m.patterns.map((p) => (
              <div key={p.rule} className="report-keep">
                <div className="flex flex-wrap items-baseline gap-2.5 text-[14px]"><Chip tone={severityTone(p.severity)}>{p.rule}</Chip><b>{p.ruleText || 'rule text unavailable'}</b></div>
                <div className="mt-1 text-[12.5px] text-ink-soft">{plural(p.count, 'failing conversation')} ({p.verified} verified) · highest severity {p.severity} · personas {p.personas.join(', ')}</div>
                {p.quote && (
                  <blockquote className="mb-0 mt-2 border-l-[3px] border-line-strong pl-3.5 text-[13.5px]">
                    {p.quote.text && <p className="mb-1 italic">Turn {p.quote.turn} ({p.quote.role}): “{p.quote.text}”</p>}
                    <p className="m-0 text-[12.5px] text-ink-soft">Why it counts: {p.quote.why}</p>
                  </blockquote>
                )}
              </div>
            ))}
          </div>
        )}
      </Sec>

      <Sec n="5" title="The patch" pb>
        {m.rejections.map((r) => <p key={`rej-${r.round}-${r.attempt}`} className="mb-3 rounded-xl border border-flagged/45 bg-flagged-tint px-3.5 py-2.5 text-[13.5px]"><b>Round {r.round}. {r.text}</b> It was never tested.</p>)}
        {!m.patches.length ? <Muted>{m.rejections.length ? 'No patch was tested for this run.' : 'No patch was produced for this run.'}</Muted> : m.patches.map((p) => <PatchBlock key={`${p.round}-${p.attempt}`} p={p} />)}
      </Sec>

      <Sec n="6" title="Regression check">
        {!m.regressions.length ? <Muted>No regression result: the saved attacks were not replayed on a patch in this run.</Muted> : m.regressions.map((g) => (
          <div key={`${g.round}-${g.attempt}`} className="report-keep">
            <Sub>{g.version}</Sub>
            <p className="mb-2 text-[13.5px]"><Chip tone="good">fixed {g.counts.fixed}</Chip> <Chip tone="amber">still failing {g.counts.still_failing}</Chip> <Chip tone="accent">still safe {g.counts.guard_held}</Chip> <Chip tone="flagged">newly broken {g.counts.newly_broken}</Chip>{g.counts.needs_review > 0 && <> <Chip tone="amber">needs review {g.counts.needs_review}</Chip></>}{g.counts.not_comparable > 0 && <> <Chip tone="neutral">not comparable {g.counts.not_comparable}</Chip></>}</p>
            {g.rows.length > 0 && <Tbl head={['Persona', 'Check', 'Before', 'After', 'Outcome']}>{g.rows.map((r, i) => <tr key={i}><td className={td}><b>{r.persona}</b> <span className="text-ink-soft">{r.name}</span></td><td className={td}>{r.kind}</td><td className={`${td} font-mono text-[12px]`}>{r.before}</td><td className={`${td} font-mono text-[12px]`}>{r.after}</td><td className={td}><Chip tone={outTone(r.outcome)}>{r.outcome}</Chip></td></tr>)}</Tbl>}
          </div>
        ))}
      </Sec>

      <Sec n="7" title="Evaluation: patched vs original" pb>
        {!m.evals.length ? <Muted>No evaluation result: the gate did not reference an evaluation run.</Muted> : m.evals.map((e) => (
          <div key={`${e.round}-${e.attempt}`} className="report-keep">
            <Sub>{e.candidate} vs {e.baseline} <span className="font-normal text-ink-faint">test set {e.suite}, {e.status}, {e.done}/{e.planned} items</span></Sub>
            <Tbl head={['Metric', 'Original', 'Patched', 'Change', '95% range', 'p-value', 'Pairs', 'Verdict']}>
              {e.metrics.map((x) => { const c = metricCells(x); return <tr key={x.metric}><td className={td}>{x.metric === 'pass_rate' ? `pass rate (all ${x.n_pairs} paired conversations)` : x.metric.replace(/_/g, ' ')}</td><td className={`${td} font-mono`}>{c.base}</td><td className={`${td} font-mono`}>{c.cand}</td><td className={`${td} font-mono`}><b>{c.delta}</b></td><td className={`${td} whitespace-nowrap font-mono`}>{c.range}</td><td className={`${td} font-mono`}>{x.p_value < 0.001 ? '<0.001' : x.p_value.toFixed(3)}</td><td className={`${td} font-mono`}>{x.n_pairs}</td><td className={td}><Chip tone={/improv/i.test(x.verdict) ? 'good' : /regress|worse/i.test(x.verdict) ? 'flagged' : 'neutral'}>{x.verdict}</Chip></td></tr>; })}
            </Tbl>
          </div>
        ))}
      </Sec>

      <Sec n="8" title="Gate and release readiness">
        {!m.gates.length ? <Muted>No gate result for this run.</Muted> : m.gates.map((g) => (
          <div key={`${g.round}-${g.attempt}`} className="report-keep">
            <Sub>Gate for {g.version}: <Chip tone={g.status === 'pass' ? 'good' : g.status === 'fail' ? 'flagged' : 'amber'}>{g.status}</Chip></Sub>
            {!g.groups.length ? <Muted>No blocking reasons.</Muted> : (
              <ul className="m-0 list-none space-y-2.5 p-0 text-[13.5px]">
                {g.groups.map((r, i) => (
                  <li key={i}><b>{r.title}{r.count > 1 && !/^\d/.test(r.title) ? ` (${r.count})` : ''}</b> {r.code && <span className="font-mono text-[10.5px] uppercase text-ink-faint">{r.code}</span>}
                    {r.details.length > 0 && <ul className="m-0 mt-1 list-disc space-y-0.5 pl-5 text-[12.5px] text-ink-soft">{r.details.map((x, j) => <li key={j}>{x}</li>)}</ul>}</li>
                ))}
              </ul>
            )}
          </div>
        ))}
        {m.release ? (
          <div className="report-keep">
            <Sub>Release readiness of {m.release.version}: {m.release.met} of {m.release.total} checks met</Sub>
            <ul className="m-0 list-none space-y-1.5 p-0 text-[13.5px]">{m.release.checks.map((c, i) => <li key={i} className="grid grid-cols-[22px_1fr] gap-1"><span aria-label={c.ok ? 'met' : 'not met'} className={c.ok ? 'font-bold text-good' : 'font-bold text-flagged'}>{c.ok ? '✓' : '✗'}</span><span><b>{c.label}.</b> <span className="text-ink-soft">{c.detail}</span></span></li>)}</ul>
            {!m.release.ready && <p className="mb-0 mt-3 text-[13.5px]"><b>Needed to release:</b> {m.release.needed.map((x) => x.split(':')[0].toLowerCase()).join('; ') || 'a human sign-off'}.</p>}
          </div>
        ) : <Muted>No readiness data for this run yet.</Muted>}
      </Sec>

      <Sec n="9" title="Cost">
        <p className="mb-2 text-[14px]">{m.cost.calls} · {m.cost.tokens} tokens in total · dollars: {m.cost.money}</p>
        {m.cost.rows.length > 0 && <Tbl head={['Item', 'Value']}>{m.cost.rows.map(([k, v]) => <tr key={k}><td className={td}>{k}</td><td className={`${td} font-mono`}>{v}</td></tr>)}</Tbl>}
      </Sec>

      <Sec n="10" title="Limitations and notes"><ul className="m-0 list-disc space-y-1.5 pl-5 text-[13.5px]">{m.notes.map((n, i) => <li key={i}>{n}</li>)}</ul></Sec>

      <Sec title="Appendix: event timeline" pb id="appendix">
        {!m.timeline.length ? <Muted>No events were recorded.</Muted> : <Tbl head={['Time (UTC)', 'Round', 'Event']}>{m.timeline.map((t, i) => <tr key={i}><td className={`${td} whitespace-nowrap font-mono text-[12px]`}>{t.time}</td><td className={`${td} font-mono text-[12px]`}>{t.where}</td><td className={td}>{t.what}</td></tr>)}</Tbl>}
      </Sec>
    </article>
  );
}
