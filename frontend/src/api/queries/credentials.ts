import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createCredential,
  deleteCredential,
  getCredential,
  listCredentialKinds,
  listCredentials,
  updateCredential,
} from "../credentials";

// Credentials: the list the picker reads, the kinds the form is generated from, and the
// mutations. Owner of the module: the node panel and settings ticket (05).

export const credentialsKey = ["credentials"] as const;
export const credentialKindsKey = ["credential-kinds"] as const;

export function credentialKey(id: string) {
  return [...credentialsKey, id] as const;
}

/** The Workspace's credentials, for the credential picker. Only metadata is read. */
export function useCredentialsQuery() {
  return useQuery({ queryKey: credentialsKey, queryFn: listCredentials });
}

/** The Credential kinds and their fields. They only change with the server, so they are kept. */
export function useCredentialKindsQuery() {
  return useQuery({
    queryKey: credentialKindsKey,
    queryFn: listCredentialKinds,
    staleTime: Number.POSITIVE_INFINITY,
  });
}

/** One Credential with the Workflows that use it. Fetched when asked (`enabled`). */
export function useCredentialQuery(id: string | null) {
  return useQuery({
    queryKey: credentialKey(id ?? ""),
    queryFn: () => getCredential(id as string),
    enabled: id !== null,
  });
}

function useCredentialMutation<TVariables, TResult>(
  action: (variables: TVariables) => Promise<TResult>,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: action,
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: credentialsKey }),
  });
}

export function useCreateCredential() {
  return useCredentialMutation(createCredential);
}

export function useUpdateCredential() {
  return useCredentialMutation(
    (variables: {
      id: string;
      name?: string;
      secret?: Record<string, unknown>;
    }) => {
      const { id, ...body } = variables;
      return updateCredential(id, body);
    },
  );
}

export function useDeleteCredential() {
  return useCredentialMutation((variables: { id: string; confirm: boolean }) =>
    deleteCredential(variables.id, variables.confirm),
  );
}
