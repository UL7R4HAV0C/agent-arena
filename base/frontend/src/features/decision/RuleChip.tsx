import { useRules } from '../../api/hooks';
import { Chip } from '../../components/ui';

/** Rule id chip; the title attribute carries the real rule text from GET /labels/rules. */
export function RuleChip({ id }: { id: string }) {
  const rules = useRules();
  const text = rules.data?.find((r) => r.id === id)?.text;
  return <span title={text ?? id}><Chip tone="neutral">{id}</Chip></span>;
}

export function useRuleText() {
  const rules = useRules();
  return (id?: string | null) => (id ? rules.data?.find((r) => r.id === id)?.text : undefined);
}
