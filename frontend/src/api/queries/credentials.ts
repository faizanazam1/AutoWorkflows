import { useQuery } from "@tanstack/react-query";
import { listCredentials } from "../credentials";

// Credentials. Owner of the module: the node panel and settings ticket (05), which adds the
// create, update, delete and kinds hooks here.

export const credentialsKey = ["credentials"] as const;

/** The Workspace's credentials, for the credential picker. Only metadata is read. */
export function useCredentialsQuery() {
  return useQuery({ queryKey: credentialsKey, queryFn: listCredentials });
}
