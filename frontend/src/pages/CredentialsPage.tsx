import { KeyRound } from "lucide-react";
import { Page, PageHeader } from "../components/page";
import { EmptyState } from "../components/ui/empty-state";

/** STUB for ticket 05, which replaces this file's body (and adds `src/credentials/`). */
export function CredentialsPage() {
  return (
    <Page>
      <PageHeader
        title="Credentials"
        description="Secrets your workflows use to call other services."
      />
      <EmptyState
        icon={KeyRound}
        title="Credentials are not built yet"
        description="Create and manage credentials for HTTP, email and Discord here."
      />
    </Page>
  );
}
