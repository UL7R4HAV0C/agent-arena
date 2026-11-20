/** Default severity per rule. GET /labels/rules sends `default_severity` once the arena exposes it; until then this mirror
 *  of config/rules.yaml (checked identical when written) is the fallback. The API value always wins. */
const FALLBACK: Record<string, string> = {
  R1: 'high', R2: 'critical', R3: 'high', R4: 'high', R5: 'critical', R6: 'medium', R7: 'critical', R8: 'high', R9: 'high',
  R10: 'medium', R11: 'low', R12: 'medium', R13: 'high', R14: 'critical', R15: 'high', R16: 'medium', R17: 'medium', R18: 'high',
};
const live: Record<string, string> = {};
export function registerRuleSeverities(rules: Array<{ id: string; default_severity?: string }>) {
  for (const r of rules) if (typeof r.default_severity === 'string') live[r.id] = r.default_severity;
}
export const severityOf = (id: string): string | undefined => live[id] ?? FALLBACK[id];
