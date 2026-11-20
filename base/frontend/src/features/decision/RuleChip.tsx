import { useRules } from '../../api/hooks';

export function useRuleText() {
  const rules = useRules();
  return (id?: string | null) => (id ? rules.data?.find((r) => r.id === id)?.text : undefined);
}
