/** Ids that come from the URL, localStorage or the server end up inside request paths: validate them first. */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const isUuid = (s: unknown): s is string => typeof s === 'string' && UUID.test(s);
/** The id itself when it is a UUID, else null (use for ids read from user-controlled places). */
export const uuidOrNull = (s: string | null | undefined): string | null => (isUuid(s) ? s : null);

/** A request path may only contain plain path characters and no dot segments or empty segments. Anything else is refused before fetch(). */
export const isSafePath = (p: string) => /^\/[A-Za-z0-9_.~:/-]*$/.test(p) && !/(^|\/)\.{1,2}(\/|$)/.test(p) && !p.includes('//');

/** Pages that show a live run in detail: everywhere else a slow poll is enough (the header only needs a rough status). */
export const onLivePage = () => { try { return /^#?\/?(live|overview|decision|arena)(\/|\?|$)/.test(window.location.hash.replace(/^#\/?/, '')); } catch { return true; } };
