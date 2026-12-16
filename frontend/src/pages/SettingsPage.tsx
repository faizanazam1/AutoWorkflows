import { Settings } from "lucide-react";
import { Page, PageHeader } from "../components/page";
import { EmptyState } from "../components/ui/empty-state";

/** STUB for ticket 05, which replaces this file's body. */
export function SettingsPage() {
  return (
    <Page>
      <PageHeader title="Settings" />
      <EmptyState
        icon={Settings}
        title="Settings are not built yet"
        description="The error workflow, theme, retention and About will live here."
      />
    </Page>
  );
}
