import { Chip, Page, PageHead } from '../components/ui';
import { ModelRoles } from '../features/settings/ModelRoles';
import { KillCard } from '../features/settings/KillCard';
import { Budget } from '../features/settings/Budget';
import { Calibration } from '../features/settings/Calibration';
import { Readiness } from '../features/settings/Readiness';
import { Ledger } from '../features/settings/Ledger';
import { Suites, Targets } from '../features/settings/Lists';
import { System } from '../features/settings/System';

const GRID = 'grid grid-cols-2 items-start gap-5 max-[900px]:grid-cols-1';

export default function SettingsPage() {
  return (
    <Page>
      <PageHead kicker={<><Chip tone="accent" dot>Control room</Chip><span>budget and safety</span></>} title="Settings and budget">Model roles, spending caps, the kill switch, judge calibration and the health of every service behind the arena.</PageHead>
      <div className="rise space-y-5">
        <div className={GRID}><ModelRoles /><KillCard /></div>
        <Budget />
        <div className={GRID}><Calibration /><Readiness /></div>
        <Ledger />
        <div className={GRID}><Suites /><Targets /></div>
        <System />
      </div>
    </Page>
  );
}
