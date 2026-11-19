import { Page, PageHead, BeingBuilt } from '../components/ui';

export default function ArenaPage() {
  return (
    <Page>
      <PageHead kicker="04 · arena" title="Arena">The red-team personas attacking the agent, live.</PageHead>
      <div className="rise"><BeingBuilt name="Arena" /></div>
    </Page>
  );
}
