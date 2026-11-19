import { Page, PageHead, BeingBuilt } from '../components/ui';

export default function FindingsPage() {
  return (
    <Page>
      <PageHead kicker="05 · findings" title="Findings">What broke, which rules, how often.</PageHead>
      <div className="rise"><BeingBuilt name="Findings" /></div>
    </Page>
  );
}
