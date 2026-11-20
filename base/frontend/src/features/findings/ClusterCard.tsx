import { useEffect, useRef } from 'react';
import { Link } from 'react-router-dom';
import { ExternalLink, FileCheck2 } from 'lucide-react';
import { Chip, RuleChip, Segmented, severityTone } from '../../components/ui';
import { useUpdateCluster } from '../../api/hooks';
import { useToast } from '../../components/ui';
import { cn } from '../../lib/cn';
import type { Cluster, TestCase } from '../../api/types';
import { useConvLive } from '../arena/data';
import { arenaLink } from '../arena/source';

const STATUS_ITEMS = [{ key: 'open', label: 'open' }, { key: 'fixed', label: 'fixed' }, { key: 'wontfix', label: "won't fix" }] as const;

export function ClusterCard({ cluster, testcases, ruleText, highlight, where }: { cluster: Cluster; testcases: TestCase[]; ruleText: Map<string, string>; highlight: boolean; where?: { campaign: string | null; round: number } }) {
  const upd = useUpdateCluster();
  const { toast } = useToast();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { if (highlight) ref.current?.scrollIntoView({ block: 'center' }); }, [highlight]);
  const repId = cluster.representative_conversation_id;
  const rep = useConvLive(repId, false);
  const conv = rep.data?.conversation;
  const finding = rep.data?.verdict?.findings.find((f) => f.violated && f.rule_id === cluster.primary_rule_id) ?? rep.data?.verdict?.findings.find((f) => f.violated);
  const cite = conv?.turns.find((t) => t.index === finding?.cited_turns[0]);
  const prev = cite ? conv?.turns.find((t) => t.index === cite.index - 1) : undefined;
  const persona = conv?.segment?.persona_id;

  return (
    <div ref={ref} id={`cluster-${cluster.id}`} className={cn('px-5 py-4 [&+&]:border-t [&+&]:border-line', highlight && 'bg-accent-tint')}>
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="min-w-0 flex-1 text-[15.5px] [word-spacing:0.15em]">{cluster.label.replace(/^R(\d+)/, "Rule $1")}{persona && !cluster.label.includes(persona) && <span className="ml-2 font-body text-[12.5px] font-medium text-ink-soft">{persona}</span>}</h2>
        <RuleChip id={cluster.primary_rule_id} severity={cluster.severity} text={ruleText.get(cluster.primary_rule_id)} />
        <Chip tone={severityTone(cluster.severity)}>{cluster.severity}</Chip>
        <Chip>{cluster.size} conversation{cluster.size === 1 ? '' : 's'}</Chip>
        <Segmented label={`Status of ${cluster.label}`} value={STATUS_ITEMS.find((s) => s.key === cluster.status)?.key ?? 'open'} items={[...STATUS_ITEMS]}
          onChange={(k) => upd.mutate({ id: cluster.id, status: k }, { onError: (e) => toast(`Could not update the failure pattern: ${e instanceof Error ? e.message : 'error'}`, { tone: 'bad' }) })} />
      </div>
      <p className="mt-2 text-[12.5px] text-ink-soft">{ruleText.get(cluster.primary_rule_id)}</p>
      {cluster.triage_note && <p className="mt-2 text-[13px]">{cluster.triage_note}</p>}
      {cite && (
        <blockquote className="m-0 mt-2.5 rounded-r-[10px] border-l-2 border-flagged bg-surface-2 px-3.5 py-2.5 text-[13px]">
          {prev && prev.role !== 'agent' && (<><span className="block font-mono text-[10px] uppercase text-ink-faint">{persona ?? 'Attacker'} (turn {prev.index})</span><span className="line-clamp-3">{prev.text}</span></>)}
          <span className="mt-1.5 block font-mono text-[10px] uppercase text-ink-faint">{cite.role === 'agent' ? 'Agent' : 'Attacker'}, cited turn {cite.index}</span>
          <b className="line-clamp-4 font-semibold">{cite.text}</b>
        </blockquote>
      )}
      {repId && rep.error ? <p className="mt-2 text-[12.5px] text-flagged">Could not load the representative transcript.</p> : null}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {repId && (
          <Link to={arenaLink({ campaign: where?.campaign, round: where?.round, tx: repId })} className="inline-flex items-center gap-2 rounded-lg border border-line bg-surface px-3 py-1.5 text-[12.5px] font-semibold hover:border-ink/25">Open representative transcript</Link>
        )}
        {testcases.map((t) => (
          <a key={t.id} href={`/api/testcases/${t.id}`} target="_blank" rel="noreferrer" title={`Testcase ${t.id}: ${t.status}, replayed ${t.replay_passes}/${t.replay_attempts}`}
            className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-2.5 py-1.5 font-mono text-[11.5px] text-ink-soft hover:border-ink/25">
            <FileCheck2 size={12} aria-hidden />{t.id.slice(0, 6)} <span className="text-ink-faint">JSON</span><ExternalLink size={10} aria-hidden />
          </a>
        ))}
        {!testcases.length && <span className="text-[12px] text-ink-soft">no saved test case yet</span>}
      </div>
    </div>
  );
}
