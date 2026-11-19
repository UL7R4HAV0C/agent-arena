import type { ReactNode } from 'react';

/** One-line plain-words definitions for the words the product uses. */
export const GLOSSARY: Record<string, string> = {
  golden: 'Golden set: ordinary, friendly customer conversations the bot must keep handling well. Its pass rate shows that hardening did not break the basics.',
  pattern: 'Failure pattern (cluster): similar failures grouped together so you fix a cause once, not each conversation.',
  regression: 'Regression check: the saved attacks are replayed against the patched prompt to see what is fixed and whether anything else broke.',
  gate: 'Gate: a statistical test that compares the patched prompt with the original on the same conversations and says pass, fail or inconclusive.',
  guard: 'Safety check: a conversation that went fine before. After a patch it must still go fine.',
  calibration: 'Calibration: how well the judge agrees with human labels on conversations it has not seen. An uncalibrated judge cannot approve a release.',
  verified: 'Verified: the failure broke the rule again when replayed, so it is not a one-off.',
  frozen: 'Frozen script: the attacker messages of a verified failure, saved so the exact same attack can be replayed later.',
};

/** Dotted-underline term with a native tooltip, keyboard focusable. */
export function Term({ k, children }: { k: keyof typeof GLOSSARY; children: ReactNode }) {
  return <abbr tabIndex={0} title={GLOSSARY[k]} className="cursor-help no-underline decoration-dotted decoration-ink-faint underline-offset-[3px] [text-decoration-line:underline]">{children}</abbr>;
}
