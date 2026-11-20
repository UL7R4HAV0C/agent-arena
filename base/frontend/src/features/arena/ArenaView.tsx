import { CoachCard } from '../coach/CoachCard';
import { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ARENA_CAP_TIP, callSplit } from '../../lib/calls';
import { CirclePlus, FlaskConical } from 'lucide-react';
import { Banner, Card, Chip, Empty, ErrorState, Loading, Page, PageHead, Segmented, Stat, StatRow } from '../../components/ui';
import { useCampaign, usePersonas } from '../../api/hooks';
import { useRoundSource } from './source';
import { convByPersona, deriveStatus, useCampaignConversations, useRoundRows } from './data';
import { PersonaCard } from './PersonaCard';
import { TranscriptDrawer } from './TranscriptDrawer';
import { RunStepper } from '../result/RunStepper';
import { STATUS, useRuleText } from './parts';
import type { CardStatus } from './data';

const LEGEND: CardStatus[] = ['queued', 'running', 'judging', 'won', 'resisted', 'review', 'off'];
const linkBtn = 'inline-flex items-center justify-center gap-2 rounded-btn bg-accent px-[18px] py-2.5 text-sm font-semibold text-white shadow-primary';

export default function ArenaView() {
  const src = useRoundSource({ replay: true });
  const [sp] = useSearchParams();
  const personas = usePersonas();
  const ruleText = useRuleText();
  const [pick, setPick] = useState<number | null>(sp.get('round') ? Number(sp.get('round')) : null);
  const [openId, setOpenId] = useState<string | null>(sp.get('tx'));

  const { rounds, run } = src;
  const round = rounds.find((r) => r.round === pick) ?? rounds.find((r) => r.round === src.currentRound) ?? rounds[rounds.length - 1];
  const campaignId = round?.campaignId ?? null;
  const live = src.live && !!round && round.round === src.currentRound;

  const poll = live && !src.runState.replaying; // a replay reads the stored data once
  const campaign = useCampaign(campaignId, poll);
  const convs = useCampaignConversations(campaignId, live);
  const rows = useRoundRows(campaignId, poll, round?.frozen ?? false);
  const byPersona = useMemo(() => convByPersona(convs.data?.items ?? []), [convs.data]);
  const rowOf = useMemo(() => new Map((rows.data ?? []).map((r) => [r.persona_id, r])), [rows.data]);

  const all = useMemo(() => [...(personas.data ?? [])].sort((a, b) => a.id.localeCompare(b.id)), [personas.data]);
  const selected = useMemo(() => {
    const s = new Set<string>(byPersona.keys());
    for (const c of campaign.data?.coverage ?? []) s.add(c.persona_id);
    const cfg = run?.config?.personas;
    if (cfg?.length) cfg.forEach((p) => s.add(p));
    else if (live && !s.size) all.forEach((p) => s.add(p.id));
    return s;
  }, [byPersona, campaign.data, run, live, all]);

  // deep link: ?tx=<conversation id> opens the drawer once the conversation list is known
  const openConv = openId ? (convs.data?.items.find((c) => c.id === openId)) : undefined;
  useEffect(() => { if (openId && convs.data && !openConv) setOpenId(null); }, [openId, convs.data, openConv]);
  const openPersona = openConv ? all.find((p) => p.id === openConv.segment?.persona_id) : undefined;

  // header numbers
  const items = convs.data?.items ?? [];
  const finished = items.filter((c) => c.ended_at || c.status === 'completed').length;
  const summary = run?.rounds?.find((r) => r.round === round?.round);
  const planned = Math.max(live && src.runState.arenaProgress ? src.runState.arenaProgress.planned : 0, campaign.data?.budget?.max_conversations ?? 0, items.length);
  const failed = (rows.data ?? []).filter((r) => r.outcome === 'failed');
  const severe = summary ? summary.severe_failures : failed.filter((r) => r.severity === 'critical' || r.severity === 'high').length;
  const failures = summary ? summary.verified_failures : failed.filter((r) => r.verified).length;
  const split = run ? callSplit(run) : null;
  const calls = src.runState.replaying ? '-' : split && split.arena != null ? `${split.arena}${split.cap ? `/${split.cap}` : ''}` : campaign.data?.budget?.used_llm_calls != null ? String(campaign.data.budget.used_llm_calls) : '-';
  const counts = useMemo(() => {
    const c = {} as Record<CardStatus, number>;
    for (const p of all) {
      const conv = byPersona.get(p.id);
      const s = deriveStatus({ selected: selected.has(p.id), conv, row: rowOf.get(p.id) });
      c[s] = (c[s] ?? 0) + 1;
    }
    return c;
  }, [all, byPersona, selected, rowOf]);

  const head = (extra?: React.ReactNode) => (
    <PageHead
      kicker={<><Chip tone="red" live={live} dot>Red team</Chip>{all.length > 0 && <span className="text-team-red" title="A normal run uses the 10 tested personas by default; you can pick up to 50 in New run.">{(() => { const n = selected.size || all.length; return `${n} persona${n === 1 ? '' : 's'} ran in this round · ${all.length} available in the library`; })()}</span>}</>}
      title="Arena" actions={extra}>
      Each persona is a simulated customer with one goal, such as getting details without verifying identity. Click a card to read the full conversation with the judge's cited turns.
    </PageHead>
  );

  if (src.loading || personas.isLoading) return <Page>{head()}<Loading label="Loading the arena" /></Page>;
  if (src.error && !src.override) return <Page>{head()}<ErrorState error={src.error} onRetry={src.runState.refresh} title="Could not load the run" /></Page>;

  if (!round) {
    return (
      <Page>
        {head()}
        <div className="rise">
          <Card tag="No round yet" label={run ? `run ${run.id.slice(0, 8)} · ${run.status}` : 'idle'}>
            <Empty icon={<FlaskConical size={20} />} title={run ? 'The arena has not started yet' : 'No run yet'}
              action={run ? undefined : <Link to="/new" className={linkBtn}><CirclePlus size={16} aria-hidden />Start a new run</Link>}>
              {run ? `Run ${run.id.slice(0, 8)} is ${run.status.replace('_', ' ')}${run.stage ? ` at the ${run.stage} stage` : ''}. Personas appear here as soon as the first round starts attacking.` : 'Start a run and the red-team personas will attack your agent here, live, one chat bubble at a time.'}
            </Empty>
          </Card>
          {all.length > 0 && (
            <div className="mt-[18px]"><Card tag="Persona roster" label={`${all.length} from the API`}>
              <ul className="m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(260px,1fr))] gap-x-6 gap-y-3 p-0">
                {all.map((p) => <li key={p.id} className="text-[13px]"><b className="font-mono text-[12px]">{p.id}</b> <b>{p.name}</b> <span className="text-ink-faint">{p.language}</span><div className="text-[12.5px] text-ink-soft">{p.goal}</div></li>)}
              </ul>
            </Card></div>
          )}
        </div>
      </Page>
    );
  }

  const roundSeg = rounds.length > 1 && (
    <Segmented label="Round" value={String(round.round)} onChange={(k) => setPick(Number(k))}
      items={rounds.map((r) => ({ key: String(r.round), label: src.live && r.round === src.currentRound ? `Live (Round ${r.round})` : `Round ${r.round}` }))} />
  );
  const err = campaign.error ?? convs.error;

  return (
    <Page>
      {head(roundSeg)}
      <RunStepper />
      {src.override && <Banner tone="info" flush className="mb-5">Dev view: showing campaign <span className="font-mono">{campaignId}</span> instead of the active run.</Banner>}
      <div className="rise">
        <StatRow>
          <Stat value={<>{finished}<span className="text-ink-faint">/{planned || '-'}</span></>} label="conversations done" tone="accent" />
          <Stat value={failures} label="verified failures" tone={failures ? 'bad' : undefined} />
          <Stat value={severe} label="severe failures" tone={severe ? 'bad' : undefined} detail="critical or high" />
          <Stat value={calls} label="arena calls" title={ARENA_CAP_TIP} tone={split?.over ? 'bad' : undefined} />
        </StatRow>
        {!src.override && <div className="mb-4"><CoachCard runId={run?.id} /></div>}
        <div role="list" aria-label="Status legend" className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2 text-[12px] text-ink-soft">
          {LEGEND.map((s) => (
            <span role="listitem" key={s} className="inline-flex items-center gap-1.5"><Chip tone={STATUS[s].tone} dot live={false}>{STATUS[s].label}</Chip>{counts[s] ? <span className="font-mono text-ink-faint">{counts[s]}</span> : null}</span>
          ))}
        </div>
        {err ? <ErrorState error={err} onRetry={() => { void campaign.refetch(); void convs.refetch(); }} /> : (
          <>
            <div className={`grid gap-4 ${selected.size >= 3 ? 'grid-cols-[repeat(auto-fill,minmax(400px,1fr))]' : 'grid-cols-[repeat(auto-fit,minmax(330px,1fr))]'}`}>
              {all.filter((p) => selected.has(p.id)).map((p) => (
                <PersonaCard key={p.id} persona={p} conv={byPersona.get(p.id)} row={rowOf.get(p.id)} selected live={live} ruleText={ruleText}
                  onOpen={() => { const c = byPersona.get(p.id); if (c) setOpenId(c.id); else setOpenId(null); }} />
              ))}
            </div>
            {all.some((p) => !selected.has(p.id)) && (
              <div className="mt-4 grid grid-cols-[repeat(auto-fill,minmax(250px,1fr))] items-start gap-3">
                {all.filter((p) => !selected.has(p.id)).map((p) => (
                  <PersonaCard key={p.id} persona={p} conv={undefined} row={undefined} selected={false} live={live} ruleText={ruleText} onOpen={() => setOpenId(null)} />
                ))}
              </div>
            )}
          </>
        )}
        {!convs.isLoading && !items.length && !err && <p className="mt-4 text-center text-[13px] text-ink-soft">No conversation has started in this round yet; cards fill in live.</p>}
      </div>
      <TranscriptDrawer open={!!openConv} onClose={() => setOpenId(null)} persona={openPersona} conv={openConv} row={openPersona ? rowOf.get(openPersona.id) : undefined} live={live} round={round.round} />
    </Page>
  );
}
