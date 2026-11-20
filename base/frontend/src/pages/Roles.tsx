import { Card, Chip, Page, PageHead, Stat, StatRow } from '../components/ui';
import { useRoles } from '../api/hooks';
import { Remote } from '../features/roles/Remote';
import { RoleCard } from '../features/roles/RoleCards';
import { num } from '../lib/format';

export default function RolesPage() {
  const q = useRoles();
  return (
    <Page>
      <PageHead kicker={<><Chip tone="accent" dot>Six roles</Chip><span>who does what</span></>} title="Roles">
        One agent under test and five roles around it. Each role has its own model, prompt and budget line, so you can see exactly what every call was for.
      </PageHead>
      <div className="rise space-y-[18px]">
        <Remote q={q} what="the role overview">{(d) => {
          const calls = d.roles.reduce((s, r) => s + (r.usage?.calls ?? 0), 0), tokens = d.roles.reduce((s, r) => s + (r.usage?.tokens_in ?? 0) + (r.usage?.tokens_out ?? 0), 0);
          return (
            <>
              <StatRow>
                <Stat tone="accent" value={String(d.roles.length)} label="roles" />
                <Stat value={num(calls)} label="LLM calls, all time" detail="from the ledger" />
                <Stat value={num(tokens)} label="tokens, all time" />
                <Stat value={d.llm_mode} label="LLM mode" />
              </StatRow>
              <Card tag="Roles" label="read live from config and the ledger">
                <div className="grid grid-cols-2 gap-3.5 max-[900px]:grid-cols-1 min-[1700px]:grid-cols-3 [&>*]:min-w-0">{d.roles.map((r) => <RoleCard key={r.role} r={r} />)}</div>
              </Card>
            </>
          );
        }}</Remote>
      </div>
    </Page>
  );
}
