import { afterEach, describe, expect, it, vi } from 'vitest';
import { submitPrompt } from './runClient';
import { useStore } from './store';

describe('submitPrompt and the "Where" scope', () => {
  afterEach(() => { vi.unstubAllGlobals(); useStore.getState().setScope(''); });

  it('sends the picked scope, shows a scope error as written, and Restart can override the picker', async () => {
    const error = '"Atlantis" is not a country, region or state in the data snapshot. Pick one from the list.';
    const fetch = vi.fn<typeof globalThis.fetch>(async () => new Response(JSON.stringify({ error }), { status: 400 }));
    vi.stubGlobal('fetch', fetch);
    useStore.getState().setScope('Atlantis');
    await submitPrompt('A magnitude 8.1 quake hits Istanbul');
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({ prompt: 'A magnitude 8.1 quake hits Istanbul', scope: 'Atlantis' });
    expect(useStore.getState().messages.at(-1)?.text).toBe(error);
    await submitPrompt('A magnitude 8.1 quake hits Istanbul', ''); // Restart of a whole-world run ignores the picker
    expect(JSON.parse(String(fetch.mock.calls[1][1]?.body)).scope).toBeUndefined();
  });
});
