import { createFileRoute } from '@tanstack/react-router';
import { ProviderKeys } from '@/features/auth/ProviderKeys';
import { MESSAGES } from '@/shared/messages';
import { PageContainer } from '@/shared/ui/page-container';

/**
 * The settings of the signed-in account, reached from its menu: the keys of the cloud providers its steps send.
 */

export const Route = createFileRoute('/_authenticated/settings')({
  component: SettingsPage,
});

function SettingsPage(): React.JSX.Element {
  return (
    <PageContainer className="grid max-w-3xl gap-6">
      <h1 className="text-2xl font-semibold tracking-tight">{MESSAGES.auth.settings.title}</h1>
      <ProviderKeys />
    </PageContainer>
  );
}
