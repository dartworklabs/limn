/** Read the result of a pin write or look up a missing answer without creating another pin. */
import { api, isRefusal } from '../platform/api.ts';

/** A successful write must identify a real pin before it can clear a draft or supply an undo target. */
function savedPin(data: PinSaved | SaveConflict | null): data is PinSaved {
  return !!data && !isRefusal(data) && Number.isSafeInteger(data.id) && data.id > 0;
}

/** A replay proves the write, idem_unknown permits another attempt, and any other answer is inconclusive. */
async function lookupPinSave(
  idem: string,
  doc: string | null | undefined,
  wait: number,
): Promise<PinSaved | SaveConflict | null> {
  try {
    const { status, data } = await api('POST /api/pin', {
      body: { idem, replay_only: true, doc: doc || undefined },
      what: '핀 저장',
      intent: 'replay',
      silent: true,
      expect: [409],
      wait,
    });
    if (status === 200 && savedPin(data) && data.replay === true) return data;
    if (status === 409 && isRefusal(data) && data.reason === 'idem_unknown') return data;
  } catch {
    // The write might still have arrived. Preserve the original failure and any queued attempt.
  }
  return null;
}

export { lookupPinSave, savedPin };
