import { api, unwrap } from "./client";

/** One credential's metadata, from GET /credentials. The secret is never returned. */
export interface CredentialSummary {
  id: string;
  name: string;
  kind: string;
  created_at: string;
  updated_at: string;
}

/** The first page of the Workspace's credentials (the list route is an untyped page). */
export const listCredentials = () =>
  unwrap<{ items: CredentialSummary[]; next_cursor: string | null }>(
    api.GET("/api/v1/credentials"),
  );
