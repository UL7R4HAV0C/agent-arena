import { Page, PageHead, BeingBuilt } from '../components/ui';

export default function LivePage() {
  return (
    <Page>
      <PageHead kicker="03 · live" title="Live run">Watch the active run stage by stage.</PageHead>
      <div className="rise"><BeingBuilt name="Live run" /></div>
    </Page>
  );
}
