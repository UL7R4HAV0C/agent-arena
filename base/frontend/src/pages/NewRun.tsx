import { Page, PageHead, BeingBuilt } from '../components/ui';

export default function NewRunPage() {
  return (
    <Page>
      <PageHead kicker="02 · wizard" title="New run">Choose an agent, pick the test, review and start a run.</PageHead>
      <div className="rise"><BeingBuilt name="New run" /></div>
    </Page>
  );
}
