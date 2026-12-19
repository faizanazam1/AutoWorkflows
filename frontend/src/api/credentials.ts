import { api, unwrap } from "./client";
import type { components } from "./schema";

/** One credential's metadata, from GET /credentials. The secret is never returned. */
export interface CredentialSummary {
  id: string;
  name: string;
  kind: string;
  /** A non-secret detail under the name (the sheet-sharing email, the SMTP host). Null when the
   * kind has none, or the Credential was saved before the detail existed. */
  display_value: string | null;
  created_at: string;
  updated_at: string;
}

/** GET /credentials/{id}: the metadata plus the Workflows that use it. */
export interface CredentialDetail extends CredentialSummary {
  used_by: { workflow_id: string; name: string }[];
}

/** One kind of credential and the fields of its secret, from GET /credential-kinds. */
export type CredentialKind = components["schemas"]["CredentialKind"];
export type CredentialKindField = components["schemas"]["CredentialKindField"];

/** The first page of the Workspace's credentials (the list route is an untyped page). */
export const listCredentials = () =>
  unwrap<{ items: CredentialSummary[]; next_cursor: string | null }>(
    api.GET("/api/v1/credentials", { params: { query: { limit: 200 } } }),
  );

export const listCredentialKinds = () =>
  unwrap<CredentialKind[]>(api.GET("/api/v1/credential-kinds"));

export const getCredential = (id: string) =>
  unwrap<CredentialDetail>(
    api.GET("/api/v1/credentials/{credential_id}", {
      params: { path: { credential_id: id } },
    }),
  );

export const createCredential = (body: {
  name: string;
  kind: string;
  secret: Record<string, unknown>;
}) => unwrap<CredentialSummary>(api.POST("/api/v1/credentials", { body }));

/** Renames, and replaces the whole secret when `secret` is given. Omit it to keep the secret. */
export const updateCredential = (
  id: string,
  body: { name?: string; secret?: Record<string, unknown> },
) =>
  unwrap<CredentialSummary>(
    api.PUT("/api/v1/credentials/{credential_id}", {
      params: { path: { credential_id: id } },
      body,
    }),
  );

/** A credential in use is only deleted with `confirm`, after the user saw what uses it. */
export const deleteCredential = (id: string, confirm: boolean) =>
  unwrap<void>(
    api.DELETE("/api/v1/credentials/{credential_id}", {
      params: { path: { credential_id: id }, query: { confirm } },
    }),
  );
