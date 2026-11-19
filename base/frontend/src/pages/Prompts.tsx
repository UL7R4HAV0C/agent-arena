import { Page, PageHead, BeingBuilt } from '../components/ui';

export default function PromptsPage() {
  return (
    <Page>
      <PageHead kicker="08 · prompts" title="Prompts and versions">Every agent version and what changed between them.</PageHead>
      <div className="rise"><BeingBuilt name="Prompts and versions" /></div>
    </Page>
  );
}
