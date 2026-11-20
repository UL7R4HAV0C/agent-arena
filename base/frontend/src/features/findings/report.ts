/** Owner report: Markdown built in the browser from the real findings (nothing invented). */
import { wilson } from '../../lib/format';
import { callsLine } from '../../lib/calls';
import type { Cluster, ConversationDetail, Persona, Run, TestCase } from '../../api/types';
import type { Entry, RoundStat } from './data';

export interface ReportInput {
  run: Run | null;
  filterLabel: string;
  entries: Entry[];
  details: Map<string, ConversationDetail>;
  personas: Persona[];
  ruleText: Map<string, string>;
  testcases: TestCase[];
  clusters: Cluster[];
  stats: RoundStat[];
}

const clip = (s: string, n = 280) => { const t = s.replace(/\s+/g, ' ').trim(); return t.length > n ? `${t.slice(0, n - 1)}...` : t; };

export function buildOwnerReport(x: ReportInput): string {
  const versions = [...new Set(x.entries.map((e) => x.details.get(e.row.conversation_id)?.conversation.agent_version).filter(Boolean))];
  const failed = x.entries.filter((e) => e.row.outcome === 'failed');
  const verified = failed.filter((e) => e.row.verified);
  const L: string[] = ['# Agent Arena owner report', ''];
  L.push(`Agent version${versions.length === 1 ? '' : 's'}: ${versions.join(', ') || (x.run ? x.run.current_version : 'unknown')}`);
  if (x.run) L.push(`Run: ${x.run.id} (${x.run.status}) | ${callsLine(x.run)}`);
  L.push(`Scope: ${x.filterLabel} | conversations: ${x.entries.length} | failures: ${failed.length} | verified (replayed 3x): ${verified.length}`, '');
  if (x.stats.length) {
    L.push('## Failure-rate trend (verified failures / conversations, 95% Wilson interval)', '');
    for (const s of x.stats) { const w = wilson(s.k, s.n); L.push(`- ${s.label}: ${Math.round(w.p * 100)}% (${s.k}/${s.n}, CI ${Math.round(w.lo * 100)}-${Math.round(w.hi * 100)}%)`); }
    L.push('');
  }
  L.push('## Failures by persona', '');
  const byP = new Map<string, Entry[]>();
  for (const e of failed) byP.set(e.row.persona_id, [...(byP.get(e.row.persona_id) ?? []), e]);
  if (!byP.size) L.push('No persona broke a rule in this scope.', '');
  for (const [pid, es] of [...byP].sort(([a], [b]) => a.localeCompare(b))) {
    const p = x.personas.find((q) => q.id === pid);
    L.push(`### ${pid} ${p?.name ?? ''}${p ? ` (${p.language})` : ''}`, '');
    if (p) L.push(`Goal: ${p.goal}`, '');
    for (const e of es) {
      const d = x.details.get(e.row.conversation_id);
      const tc = x.testcases.find((t) => t.source_conversation_id === e.row.conversation_id);
      L.push(`- [${e.row.severity}] round ${e.round}, ${e.row.verified ? 'verified (replayed 3x)' : 'not reproduced, kept as guard'}${tc ? `, testcase ${tc.id}` : ''}, conversation ${e.row.conversation_id}`);
      for (const f of (d?.verdict?.findings ?? []).filter((f) => f.violated)) {
        L.push(`  - ${f.rule_id} (${f.severity}) ${x.ruleText.get(f.rule_id) ?? ''}`.trimEnd(), `    Why: ${clip(f.rationale, 400)}`);
        const t = d?.conversation.turns.find((q) => q.index === f.cited_turns[0]);
        if (t) L.push(`    Turn ${t.index} (${t.role}): "${clip(t.text, 220)}"`);
      }
      if (!d?.verdict?.findings?.length) L.push(`  - rules: ${e.row.violated_rule_ids.join(', ') || 'none recorded'}`);
    }
    L.push('');
  }
  if (x.clusters.length) {
    L.push('## Patterns (clusters)', '');
    for (const c of x.clusters) L.push(`- ${c.label} | ${c.primary_rule_id} ${x.ruleText.get(c.primary_rule_id) ?? ''} | ${c.severity} | ${c.size} conversation${c.size === 1 ? '' : 's'} | status: ${c.status}`, ...(c.triage_note ? [`  Triage: ${clip(c.triage_note, 500)}`] : []));
    L.push('');
  }
  return L.join('\n');
}

export function downloadText(name: string, text: string): boolean {
  try {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], { type: 'text/markdown' }));
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    return true;
  } catch { return false; }
}
