import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { KeyRoundIcon, TrashIcon } from 'lucide-react';
import { useState } from 'react';
import type { ProviderKeyStateSchema } from '@/api';
import {
  listProviderKeysApiV1AccountProviderKeysGetOptions,
  listProviderKeysApiV1AccountProviderKeysGetQueryKey,
  removeProviderKeyApiV1AccountProviderKeysProviderDeleteMutation,
  saveProviderKeyApiV1AccountProviderKeysProviderPutMutation,
} from '@/api/@tanstack/react-query.gen';
import { describeError } from '@/shared/http/problem';
import { invalidateModels, refreshQueries } from '@/shared/http/queries';
import { MESSAGES } from '@/shared/messages';
import { Badge } from '@/shared/ui/badge';
import { Button } from '@/shared/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/shared/ui/card';
import { ErrorAlert } from '@/shared/ui/error-alert';
import { TextField } from '@/shared/ui/text-field';

/**
 * The keys of the cloud providers the signed-in account saves: a row for each provider with whether a key is saved, a
 * field for a new key, and the buttons that save it and remove the saved one.
 *
 * The server never sends a key back, so the field starts empty and is emptied again once the key is saved. A save or a
 * removal reads the list again, and the models of every processor too, whose cloud models are ready only with a key.
 */

const labels = MESSAGES.auth.settings.providerKeys;

/** Read again the list of the keys and the models of every processor, which a saved or removed key changes. */
function useRefreshKeys(): () => Promise<void> {
  const queryClient = useQueryClient();
  return async () => {
    await Promise.all([
      refreshQueries(queryClient, {
        queryKey: listProviderKeysApiV1AccountProviderKeysGetQueryKey(),
      }),
      invalidateModels(queryClient),
    ]);
  };
}

function ProviderKeyRow({ state }: { state: ProviderKeyStateSchema }): React.JSX.Element {
  const refresh = useRefreshKeys();
  const [key, setKey] = useState('');

  const save = useMutation({
    ...saveProviderKeyApiV1AccountProviderKeysProviderPutMutation(),
    // The cache keeps what a mutation sent for gcTime after its reset, and what this one sent is the key
    gcTime: 0,
    onSuccess: async () => {
      setKey('');
      // The reset leaves the mutation unused, which the cache then drops at once
      save.reset();
      await refresh();
    },
  });

  const remove = useMutation({
    ...removeProviderKeyApiV1AccountProviderKeysProviderDeleteMutation(),
    onSuccess: refresh,
  });

  const busy = save.isPending || remove.isPending;
  const failure = save.error ?? remove.error;

  return (
    <li
      className="grid gap-3 border-b pb-4 last:border-b-0 last:pb-0"
      data-testid="provider-key"
      data-provider={state.provider}
      data-saved={state.saved}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="font-medium">{state.label}</span>
        <Badge variant={state.saved ? 'default' : 'outline'}>
          {state.saved ? labels.saved : labels.notSaved}
        </Badge>
      </div>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          // A row shows the error of one action, so the error of the other is cleared when one starts
          remove.reset();
          save.mutate({ path: { provider: state.provider }, body: { key } });
        }}
      >
        <div className="min-w-64 flex-1">
          <TextField
            label={labels.field(state.label)}
            type="password"
            autoComplete="new-password"
            spellCheck={false}
            placeholder={state.saved ? labels.replace : labels.placeholder}
            value={key}
            onChange={(event) => setKey(event.target.value)}
          />
        </div>
        <Button
          type="submit"
          size="sm"
          disabled={busy || key.trim() === ''}
          aria-label={labels.saveFor(state.label)}
        >
          <KeyRoundIcon />
          {save.isPending ? labels.saving : labels.save}
        </Button>
        {state.saved ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={busy}
            aria-label={labels.removeFor(state.label)}
            onClick={() => {
              save.reset();
              remove.mutate({ path: { provider: state.provider } });
            }}
          >
            <TrashIcon />
            {remove.isPending ? labels.removing : labels.remove}
          </Button>
        ) : null}
      </form>
      {failure === null ? null : <ErrorAlert message={describeError(failure)} />}
    </li>
  );
}

export function ProviderKeys(): React.JSX.Element {
  const keys = useQuery(listProviderKeysApiV1AccountProviderKeysGetOptions());

  return (
    <Card data-testid="provider-keys">
      <CardHeader>
        <CardTitle>{labels.title}</CardTitle>
        <CardDescription>{labels.description}</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        {keys.isPending ? <p className="text-sm text-muted-foreground">{labels.loading}</p> : null}
        {keys.error === null ? null : <ErrorAlert message={describeError(keys.error)} />}
        <ul className="grid gap-4">
          {(keys.data ?? []).map((state) => (
            <ProviderKeyRow key={state.provider} state={state} />
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
