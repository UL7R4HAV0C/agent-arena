export type ClassValue = string | false | null | undefined | 0;
export const cn = (...v: ClassValue[]) => v.filter(Boolean).join(' ');
