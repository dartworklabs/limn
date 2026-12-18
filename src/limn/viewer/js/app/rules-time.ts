// ------------------------------------------------ When, as a wall clock reads it
// A stored time ('2026-12-18 14:02:11', the server's form) as its parts and as the absolute words the viewer shows: a
// pin's and a comment's time (pins/view-time.ts) and the pair switch's tip (documents/view-pair-switch.ts). Pure but
// for the device's time zone and the current year.

// A stored time as its wall-clock parts and the instant they name on this device ({y, mo, d, md:'MM-DD', hm:'HH:MM',
// t}), or null for a string that is no time. Pure but for the device's time zone.
function timeParts(stamp: string | null | undefined) {
  const match = /^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d)/.exec(String(stamp || ''));
  if (!match) return null;
  return {
    y: +match[1],
    mo: +match[2],
    d: +match[3],
    md: match[2] + '-' + match[3],
    hm: match[4] + ':' + match[5],
    t: new Date(+match[1], +match[2] - 1, +match[3], +match[4], +match[5]).getTime(),
  };
}
// The absolute part of a comment's time: 'MM-DD HH:MM', with the year ('2025-09-25 00:01') when it is not now's. A
// string that is no time comes back as it is. now is injected by tests.
function timeAbs(stamp: string | null | undefined, now?: number): string {
  const parts = timeParts(stamp);
  if (!parts) return String(stamp || '');
  return (
    (parts.y === new Date(now == null ? Date.now() : now).getFullYear() ? '' : parts.y + '-') +
    parts.md +
    ' ' +
    parts.hm
  );
}

export { timeAbs, timeParts };
