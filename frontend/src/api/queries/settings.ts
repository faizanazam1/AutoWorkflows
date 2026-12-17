// Workspace settings (Error workflow) and the system endpoint (version and health). Owner of the
// module: the node panel and settings ticket (05). The fetchers are in `api/settings.ts`.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getSystem, getWorkspace, setErrorWorkflow } from "../settings";

export const settingsKey = ["settings"] as const;
export const systemKey = ["system"] as const;

export function useWorkspaceQuery() {
  return useQuery({ queryKey: settingsKey, queryFn: getWorkspace });
}

export function useSetErrorWorkflow() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (workflowId: string | null) => setErrorWorkflow(workflowId),
    onSuccess: (workspace) => queryClient.setQueryData(settingsKey, workspace),
  });
}

export function useSystemQuery() {
  return useQuery({ queryKey: systemKey, queryFn: getSystem });
}
