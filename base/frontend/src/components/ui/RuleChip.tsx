import { ShieldAlert } from 'lucide-react';
import { useRules } from '../../api/hooks';
import { cn } from '../../lib/cn';
import { severityOf } from '../../lib/rules';
import { PortalTip } from './PortalTip';

const SEV: Record<string, string> = {
  critical: 'bg-flagged text-white border-transparent',
  high: 'bg-flagged-tint text-flagged border-transparent',
  medium: 'bg-amber-tint text-amber border-transparent',
  low: 'bg-surface-2 text-ink-soft border-line',
};

/** "Rule 16": a safety rule, coloured by severity (given, else the rule's default), with the rule text in a portal tooltip. */
export function RuleChip({ id, severity, className, text, compact }: { id: string; severity?: string; className?: string; text?: string; compact?: boolean }) {
  const rules = useRules();
  const body = text ?? rules.data?.find((r) => r.id === id)?.text;
  const sev = severity && severity !== 'none' ? severity : severityOf(id);
  const n = id.replace(/^R/, '');
  return (
    <PortalTip text={body ? <><b className="font-semibold">Rule {n}</b>{sev ? ` (${sev})` : ''}: {body}</> : `Rule ${n}`}>
      <span tabIndex={0} aria-label={`Rule ${n}${body ? `: ${body}` : ''}`}
        className={cn('inline-flex cursor-help items-center gap-1 whitespace-nowrap rounded-md border px-1.5 py-0.5 font-mono text-[10.5px] font-semibold', SEV[sev ?? ''] ?? SEV.low, className)}>
        <ShieldAlert size={10} aria-hidden />{compact ? `R${n}` : `Rule ${n}`}
      </span>
    </PortalTip>
  );
}
