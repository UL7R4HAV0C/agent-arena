import type { ReactNode } from 'react';
import { Button, Modal } from '../../components/ui';

/** Small confirm dialog used for every action that spends money, flips the kill switch or writes to MLflow. */
export function Confirm({ open, onClose, onConfirm, title, children, confirmLabel, danger, loading }: {
  open: boolean; onClose: () => void; onConfirm: () => void; title: string; children: ReactNode; confirmLabel: string; danger?: boolean; loading?: boolean;
}) {
  return (
    <Modal open={open} onClose={onClose} title={title}
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant={danger ? 'danger' : 'primary'} loading={loading} onClick={onConfirm}>{confirmLabel}</Button></>}>
      <div className="space-y-3 text-sm text-ink-soft">{children}</div>
    </Modal>
  );
}
