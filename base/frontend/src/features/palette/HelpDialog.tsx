import { Modal } from '../../components/ui';
import { GO_KEYS, OTHER_KEYS } from './shortcuts';

const Kbd = ({ children }: { children: string }) => <kbd className="inline-flex min-w-[22px] items-center justify-center rounded-md border border-line-strong bg-surface-2 px-1.5 py-0.5 font-mono text-[11.5px] font-medium text-ink">{children}</kbd>;

export function HelpDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  return (
    <Modal open={open} onClose={onClose} title="Keyboard shortcuts">
      <section aria-label="General">
        <ul className="m-0 flex list-none flex-col gap-2 p-0 text-[13.5px]">
          {OTHER_KEYS.map((k) => (
            <li key={k.label} className="flex items-center justify-between gap-4"><span className="text-ink-soft">{k.label}</span><span className="flex items-center gap-1">{k.keys.map((x, i) => <span key={x} className="flex items-center gap-1">{i > 0 && <span aria-hidden className="text-ink-faint">+</span>}<Kbd>{x}</Kbd></span>)}</span></li>
          ))}
        </ul>
      </section>
      <h4 className="mb-2 mt-5 text-[12px] font-semibold uppercase tracking-[0.08em] text-ink-faint">Go to page: press G, then</h4>
      <ul className="m-0 grid list-none grid-cols-2 gap-x-6 gap-y-2 p-0 text-[13.5px] max-[520px]:grid-cols-1">
        {GO_KEYS.map((k) => (
          <li key={k.key} className="flex items-center justify-between gap-3"><span className="text-ink-soft">{k.label}</span><span className="flex items-center gap-1"><Kbd>G</Kbd><span aria-hidden className="text-ink-faint">then</span><Kbd>{k.key.toUpperCase()}</Kbd></span></li>
        ))}
      </ul>
      <p className="mt-4 text-[12px] text-ink-faint">Shortcuts are off while you type in a field.</p>
    </Modal>
  );
}
