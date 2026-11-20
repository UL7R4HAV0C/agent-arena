/** Tokens mirror the editorial prototype (original design prototype). The CSS variables live in src/index.css. */
const v = (n) => `var(--${n})`;
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: v('bg'),
        surface: v('surface'),
        'surface-2': v('surface-2'),
        ink: v('ink'),
        'ink-soft': v('ink-soft'),
        'ink-faint': v('ink-faint'),
        line: v('border'),
        'line-strong': v('border-strong'),
        accent: v('accent'),
        'accent-ink': v('accent-ink'),
        'accent-tint': v('accent-tint'),
        'team-red': v('team-red'),
        'team-red-tint': v('team-red-tint'),
        'team-red-border': v('team-red-border'),
        'team-blue': v('team-blue'),
        'team-blue-tint': v('team-blue-tint'),
        good: v('good'),
        'good-tint': v('good-tint'),
        flagged: v('flagged'),
        'flagged-tint': v('flagged-tint'),
        amber: v('amber'),
        'amber-tint': v('amber-tint'),
      },
      fontFamily: {
        display: ['"Inter Tight"', '-apple-system', 'sans-serif'],
        body: ['Inter', '-apple-system', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'monospace'],
      },
      borderRadius: { card: '16px', btn: '10px', chip: '12px' },
      boxShadow: {
        card: '0 1px 2px var(--shadow-1), 0 16px 32px -22px var(--shadow-2)',
        chip: '0 1px 2px var(--shadow-1)',
        lift: '0 1px 2px var(--shadow-1), 0 14px 24px -16px var(--shadow-2)',
        primary: '0 8px 18px -8px rgba(0,113,227,0.5)',
      },
      transitionTimingFunction: { ease: 'cubic-bezier(0.16, 1, 0.3, 1)', spring: 'cubic-bezier(0.32, 0.72, 0, 1)' },
      keyframes: {
        rise: { from: { opacity: '0', transform: 'translateY(10px)' }, to: { opacity: '1', transform: 'translateY(0)' } },
        spin: { to: { transform: 'rotate(360deg)' } },
      },
      animation: { rise: 'rise 420ms cubic-bezier(0.16, 1, 0.3, 1) both' },
    },
  },
  plugins: [],
};
