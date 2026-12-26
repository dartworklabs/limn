import { leavesUnsure } from '../platform/api.ts';
import { sourceOk } from '../platform/notices.ts';
import { markMine } from './state.ts';

// A write to a pin is given up without an answer after a save's wait (platform/api.ts API_WAIT.SAVE), and its answer can
// be lost on the way back or be a server failure (leavesUnsure). The server may have done it all the same, and only the
// list read after it says so. The delete has the same rule in its own order (flow-actions.ts dropPin), an edit and a
// reply find theirs in the pin they retry on.
/**
 * Read the lists again with reload after a write to pin id: act is the last part of its path and error what it failed
 * with, null for one that was answered. Returns whether a write that may be done was done all the same - shown says,
 * from the new lists, that the pin is as asked. Then its failure goes from the screen, and the lists did not announce
 * the change as somebody else's. A refusal (4xx) says that it was not done.
 */
async function reloadAfterWrite(
  id: number | null,
  act: 'close' | 'confirm' | 'reopen' | 'restore' | 'purge' | 'unclaim',
  error: unknown,
  reload: () => Promise<unknown>,
  shown: () => boolean,
): Promise<boolean> {
  const lost = !!error && leavesUnsure(error);
  if (lost) markMine(id);
  await reload();
  if (!lost || !shown()) return false;
  sourceOk('POST /api/pins/' + id + '/' + act);
  return true;
}

export { reloadAfterWrite };
