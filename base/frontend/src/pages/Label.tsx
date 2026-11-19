import { Page, PageHead } from '../components/ui';
import { LabelView } from '../features/label/LabelView';

export default function LabelPage() {
  return (
    <Page>
      <PageHead kicker="08 · label" title="Label and calibrate">Label conversations blind, then see how far the judge agrees with people. A passing holdout calibration is what lets the release trust the judge.</PageHead>
      <LabelView />
    </Page>
  );
}
