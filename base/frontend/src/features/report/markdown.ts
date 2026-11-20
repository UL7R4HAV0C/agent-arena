/** Full report as Markdown, built from the same ReportModel the screen renders. */

import { clip, DIFF_LIMIT, type ReportModel } from './model';
import { metricCells } from '../result/helpers';

const cell = (s: string | number) => String(s).replace(/\|/g, '\\|').replace(/\s+/g, ' ');
const table = (head: string[], rows: Array<Array<string | number>>) => [`| ${head.join(' | ')} |`, `| ${head.map(() => '---').join(' | ')} |`, ...rows.map((r) => `| ${r.map(cell).join(' | ')} |`), ''];

export function reportMarkdown(m: ReportModel): string {
  const L: string[] = [`# Agent Arena report: run ${m.runId.slice(0, 8)}`, ''];
  if (m.live) L.push('> Run in progress: this report was generated mid-run and will change.', '');
  L.push(...m.header.map(([k, v]) => `- **${k}:** ${v}`), '', '## 1. Executive summary', '', `**${m.headline}**`, '', ...m.summary.map((s) => `- ${s}`), '');
  L.push('## 2. Baseline (starting point)', '', ...m.baseline.map((s) => `- ${s}`), '');
  L.push('## 3. Results per persona', '');
  L.push(...(m.personas.length ? table(['Round', 'Persona', 'Outcome', 'Severity', 'Rules broken', 'Verified'], m.personas.map((p) => [p.round, `${p.id} ${p.name}`.trim(), p.outcome, p.severity, p.rules.join(', ') || '-', p.verified ? 'yes' : 'no'])) : ['No per-persona results were recorded.', '']));
  L.push('## 4. Top failure patterns', '');
  if (!m.patterns.length) L.push('No failing conversations, so no patterns.', '');
  for (const p of m.patterns) {
    L.push(`### ${p.rule}: ${p.ruleText || 'rule text unavailable'}`, '', `${p.count} failing conversation${p.count === 1 ? '' : 's'} (${p.verified} verified), highest severity ${p.severity}, personas ${p.personas.join(', ')}.`, '');
    if (p.quote) {
      if (p.quote.text) L.push(`> Turn ${p.quote.turn} (${p.quote.role}): "${p.quote.text}"`, '');
      L.push(`Why it counts: ${p.quote.why}`, `Conversation: ${p.quote.conversation}`, '');
    }
  }
  L.push('## 5. The patch', '');
  for (const r of m.rejections) L.push(`Round ${r.round}. ${r.text} It was never tested.`, '');
  if (!m.patches.length) L.push(m.rejections.length ? 'No patch was tested for this run.' : 'No patch was produced for this run.', '');
  for (const p of m.patches) {
    L.push(`### ${p.version} (round ${p.round}, attempt ${p.attempt})`, '', `- Lineage: ${p.lineage.join(' -> ')}`, `- Decision: ${p.decision}`,
      `- Prompt length: ${p.wordsBefore ?? '?'} to ${p.wordsAfter ?? '?'} words${p.ratio ? ` (${p.ratio.toFixed(2)}x, limit 1.5x)` : ''}`, `- Changes: ${p.changes.length}${p.ops.length ? ` (${p.ops.map((o) => `${o.n} ${o.op.toLowerCase()}`).join(', ')})` : ''}`, '');
    if (p.changes.length) L.push(...p.changes.map((c, i) => `${i + 1}. **${c.op}** ${c.rule ? `[${c.rule}${c.ruleText ? `: ${c.ruleText}` : ''}] ` : ''}${c.change}`), '');
    if (p.diff) {
      const shown = p.diff.changed.slice(0, DIFF_LIMIT);
      L.push(`Prompt diff: ${p.diff.adds} lines added, ${p.diff.dels} removed. First ${shown.length} changed lines:`, '', '```diff', ...shown.map((x) => `${x.t === 'add' ? '+' : '-'} ${clip(x.s, 400)}`), '```');
      if (p.diff.changed.length > shown.length) L.push(`... and ${p.diff.changed.length - shown.length} more changed lines`);
      L.push('');
    } else L.push('Prompt diff unavailable (prompt text could not be loaded).', '');
  }
  L.push('## 6. Regression check (saved attacks replayed on the patch)', '');
  if (!m.regressions.length) L.push('No regression result for this run.', '');
  for (const g of m.regressions) {
    L.push(`### ${g.version}`, '', `Fixed ${g.counts.fixed}, still failing ${g.counts.still_failing}, still safe ${g.counts.guard_held}, newly broken ${g.counts.newly_broken}${g.counts.needs_review ? `, needs review ${g.counts.needs_review}` : ''}${g.counts.not_comparable ? `, not comparable (needed review before) ${g.counts.not_comparable}` : ''}.`, '');
    if (g.rows.length) L.push(...table(['Persona', 'Check', 'Before', 'After', 'Outcome'], g.rows.map((r) => [`${r.persona} ${r.name}`.trim(), r.kind, r.before, r.after, r.outcome])));
  }
  L.push('## 7. Evaluation: patched vs original', '');
  if (!m.evals.length) L.push('No evaluation result for this run.', '');
  for (const e of m.evals) {
    L.push(`### ${e.candidate} vs ${e.baseline} on ${e.suite} (${e.status}, ${e.done}/${e.planned} items)`, '');
    L.push(...table(['Metric', 'Original', 'Patched', 'Change', '95% range', 'p-value', 'Pairs', 'Verdict'], e.metrics.map((x) => { const c = metricCells(x); return [x.metric === 'pass_rate' ? `pass rate (all ${x.n_pairs} paired conversations)` : x.metric.replace(/_/g, ' '), c.base, c.cand, c.delta, c.range, x.p_value < 0.001 ? '<0.001' : x.p_value.toFixed(3), x.n_pairs, x.verdict]; })));
  }
  L.push('## 8. Gate and release readiness', '');
  if (!m.gates.length) L.push('No gate result for this run.', '');
  for (const g of m.gates) {
    L.push(`### Gate for ${g.version}: ${g.status.toUpperCase()}`, '');
    L.push(...(g.groups.length ? g.groups.flatMap((r) => [`- **${r.title}${r.count > 1 && !/^\d/.test(r.title) ? ` (${r.count})` : ''}**${r.code ? ` \`${r.code}\`` : ''}`, ...r.details.map((x) => `  - ${x}`)]) : ['No blocking reasons.']), '');
  }
  if (m.release) {
    L.push(`### Release readiness of ${m.release.version}: ${m.release.met} of ${m.release.total} checks met`, '', ...m.release.checks.map((c) => `- [${c.ok ? 'x' : ' '}] ${c.label}: ${c.detail}`), '');
    if (!m.release.ready) L.push('Needed to release:', ...m.release.needed.map((x) => `- ${x}`), '');
  }
  L.push('## 9. Cost', '', `- LLM calls: ${m.cost.calls}`, `- Tokens (run total): ${m.cost.tokens}`, `- Dollar cost: ${m.cost.money}`, '');
  if (m.cost.rows.length) L.push(...table(['Item', 'Value'], m.cost.rows));
  L.push('## 10. Limitations and notes', '', ...m.notes.map((n) => `- ${n}`), '');
  L.push('## Appendix: event timeline', '', ...table(['Time (UTC)', 'Round', 'Event'], m.timeline.map((t) => [t.time, t.where, t.what])));
  return `${L.join('\n').replace(/\n{3,}/g, '\n\n').trim()}\n`;
}

export function downloadMarkdown(name: string, text: string): boolean {
  try {
    const a = document.createElement('a');
    const url = URL.createObjectURL(new Blob([text], { type: 'text/markdown' }));
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
    return true;
  } catch { return false; }
}
