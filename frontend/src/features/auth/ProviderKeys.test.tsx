import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ProviderKeyStateSchema } from '@/api';
import { ProviderKeys } from '@/features/auth/ProviderKeys';
import { ProblemError } from '@/shared/http/problem';

/**
 * The keys of the cloud providers in the settings of the account: a row for each provider with whether a key is saved,
 * the field and the button that save a new key, and the button that removes a saved one.
 *
 * The generated client is replaced by functions the test reads, so what the section sends is seen as the server gets it.
 */

const sdk = vi.hoisted(() => ({ list: vi.fn(), save: vi.fn(), remove: vi.fn() }));

vi.mock('@/api/sdk.gen', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sdk.gen')>()),
  listProviderKeysApiV1AccountProviderKeysGet: sdk.list,
  saveProviderKeyApiV1AccountProviderKeysProviderPut: sdk.save,
  removeProviderKeyApiV1AccountProviderKeysProviderDelete: sdk.remove,
}));

const KEY = 'sk-ant-a-key-of-a-test';

const STATES: ProviderKeyStateSchema[] = [
  { provider: 'google', label: 'Google Gemini', saved: false },
  { provider: 'anthropic', label: 'Anthropic Claude', saved: true },
  { provider: 'openai', label: 'OpenAI', saved: false },
];

describe('ProviderKeys', () => {
  let container: HTMLDivElement;
  let root: Root;
  let client: QueryClient;

  beforeEach(() => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);

    sdk.list.mockReset();
    sdk.save.mockReset();
    sdk.remove.mockReset();
    sdk.list.mockResolvedValue({ data: STATES });
    sdk.save.mockResolvedValue({ data: undefined });
    sdk.remove.mockResolvedValue({ data: undefined });

    container = document.createElement('div');
    document.body.append(container);
    root = createRoot(container);
    client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });

    act(() =>
      root.render(
        <QueryClientProvider client={client}>
          <ProviderKeys />
        </QueryClientProvider>,
      ),
    );
  });

  afterEach(() => {
    act(() => root.unmount());
    container.remove();
    client.clear();
    vi.unstubAllGlobals();
  });

  const row = (provider: string): HTMLElement => {
    const found = container.querySelector<HTMLElement>(
      `[data-testid="provider-key"][data-provider="${provider}"]`,
    );
    if (!found) throw new Error(`Missing the row of ${provider}`);
    return found;
  };

  const buttons = (provider: string): HTMLButtonElement[] => [
    ...row(provider).querySelectorAll('button'),
  ];

  const field = (provider: string): HTMLInputElement => {
    const input = row(provider).querySelector('input');
    if (!input) throw new Error(`Missing the field of ${provider}`);
    return input;
  };

  async function type(provider: string, value: string): Promise<void> {
    const input = field(provider);
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
    await act(async () => {
      setter?.call(input, value);
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
  }

  it('lists every provider with its label and whether a key is saved, and no key', async () => {
    await vi.waitFor(() =>
      expect(container.querySelectorAll('[data-testid="provider-key"]')).toHaveLength(3),
    );

    expect(row('anthropic').dataset.saved).toBe('true');
    expect(row('anthropic').textContent).toContain('Key saved');
    expect(row('google').textContent).toContain('Google Gemini');
    expect(row('google').textContent).toContain('No key');

    expect(field('anthropic').type).toBe('password');
    // A password manager offers the password of the site to a field that may take a password
    expect(field('anthropic').autocomplete).toBe('new-password');
    expect(field('anthropic').value).toBe('');
  });

  it('saves the typed key for its provider, then empties the field and reads the list again', async () => {
    await vi.waitFor(() => expect(row('google')).toBeTruthy());
    const [save] = buttons('google');
    expect(save?.disabled).toBe(true);

    await type('google', KEY);
    await act(async () => save?.click());

    expect(sdk.save.mock.calls[0]?.[0]).toMatchObject({
      path: { provider: 'google' },
      body: { key: KEY },
    });
    await vi.waitFor(() => expect(field('google').value).toBe(''));
    expect(sdk.list).toHaveBeenCalledTimes(2);
  });

  it('keeps no saved key in the cache of the mutations', async () => {
    await vi.waitFor(() => expect(row('google')).toBeTruthy());

    await type('google', KEY);
    await act(async () => buttons('google')[0]?.click());

    await vi.waitFor(() => expect(field('google').value).toBe(''));
    await vi.waitFor(() =>
      expect(
        JSON.stringify(
          client
            .getMutationCache()
            .getAll()
            .map((m) => m.state),
        ),
      ).not.toContain(KEY),
    );
  });

  it('offers to remove a saved key only, and removes it for its provider', async () => {
    await vi.waitFor(() => expect(row('anthropic')).toBeTruthy());
    expect(buttons('google')).toHaveLength(1);
    const remove = buttons('anthropic').find((button) => button.textContent === 'Remove');

    await act(async () => remove?.click());

    expect(sdk.remove.mock.calls[0]?.[0]).toMatchObject({ path: { provider: 'anthropic' } });
    await vi.waitFor(() => expect(sdk.list).toHaveBeenCalledTimes(2));
  });

  it('says why a key was refused and keeps what was typed', async () => {
    sdk.save.mockRejectedValue(new ProblemError('The key is too long.', 422, null, []));
    await vi.waitFor(() => expect(row('openai')).toBeTruthy());

    await type('openai', KEY);
    await act(async () => buttons('openai')[0]?.click());

    await vi.waitFor(() => expect(row('openai').textContent).toContain('The key is too long.'));
    expect(field('openai').value).toBe(KEY);
  });

  it('drops the error of a failed removal once a save succeeds', async () => {
    sdk.remove.mockRejectedValueOnce(new ProblemError('The removal was refused.', 409, null, []));
    await vi.waitFor(() => expect(row('anthropic')).toBeTruthy());
    const remove = buttons('anthropic').find((button) => button.textContent === 'Remove');

    await act(async () => remove?.click());
    await vi.waitFor(() =>
      expect(row('anthropic').textContent).toContain('The removal was refused.'),
    );
    await type('anthropic', KEY);
    await act(async () => buttons('anthropic')[0]?.click());

    await vi.waitFor(() => expect(field('anthropic').value).toBe(''));
    expect(row('anthropic').textContent).not.toContain('The removal was refused.');
  });

  it('drops the error of a failed save once a removal succeeds', async () => {
    sdk.save.mockRejectedValueOnce(new ProblemError('The key is too long.', 422, null, []));
    await vi.waitFor(() => expect(row('anthropic')).toBeTruthy());

    await type('anthropic', KEY);
    await act(async () => buttons('anthropic')[0]?.click());
    await vi.waitFor(() => expect(row('anthropic').textContent).toContain('The key is too long.'));
    const remove = buttons('anthropic').find((button) => button.textContent === 'Remove');
    await act(async () => remove?.click());

    await vi.waitFor(() => expect(sdk.remove).toHaveBeenCalledTimes(1));
    await vi.waitFor(() =>
      expect(row('anthropic').textContent).not.toContain('The key is too long.'),
    );
  });
});
