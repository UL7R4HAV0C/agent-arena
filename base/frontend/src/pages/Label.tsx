import { Chip, Page, PageHead } from '../components/ui';
import { LabelView } from '../features/label/LabelView';

export default function LabelPage() {
  return (
    <Page>
      <PageHead kicker={<><Chip tone="accent" dot>Calibration</Chip><span>blind labelling</span></>} title="Label and calibrate">Label conversations blind, then see how far the judge agrees with people. A passing holdout calibration is what lets the release trust the judge.</PageHead>
      <LabelView />
    </Page>
  );
}
