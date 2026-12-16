import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import type { Draft, Workflow } from "../types";
import {
  archiveWorkflow,
  createWorkflow,
  disableWorkflow,
  enableWorkflow,
  getWorkflow,
  listBodyUpdates,
  listVersions,
  listWorkflows,
  publishWorkflow,
  renameWorkflow,
  rollbackWorkflow,
  saveWorkflowDraft,
} from "../workflows";

// Workflow list and detail, Draft saving, Publish, Versions. Owner of the module: the dashboard
// ticket (07) adds the overview, import, export, duplicate and starters hooks here.

export const workflowsKey = ["workflows"] as const;

export function workflowKey(id: string) {
  return ["workflows", id] as const;
}

/** Under workflowKey, so invalidating the Workflow also refreshes its versions and Body updates. */
export function versionsKey(id: string) {
  return [...workflowKey(id), "versions"] as const;
}

export function bodyUpdatesKey(id: string) {
  return [...workflowKey(id), "body-updates"] as const;
}

export function useWorkflowsQuery() {
  return useInfiniteQuery({
    queryKey: workflowsKey,
    queryFn: ({ pageParam }) => listWorkflows(pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
  });
}

/** Workflow mutations. Each one refreshes the list it changed. */
function useWorkflowMutation<TVariables>(
  action: (variables: TVariables) => Promise<unknown>,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: action,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: workflowsKey }),
  });
}

export function useCreateWorkflow() {
  return useWorkflowMutation((name: string) => createWorkflow(name));
}

export function useToggleWorkflow() {
  return useWorkflowMutation((workflow: Workflow) =>
    workflow.enabled
      ? disableWorkflow(workflow.id)
      : enableWorkflow(workflow.id),
  );
}

export function useArchiveWorkflow() {
  return useWorkflowMutation((workflow: Workflow) =>
    archiveWorkflow(workflow.id),
  );
}

/** One Workflow with its Draft. The editor reads it once and then keeps its own copy. */
export function useWorkflowQuery(id: string) {
  return useQuery({
    queryKey: workflowKey(id),
    queryFn: () => getWorkflow(id),
  });
}

/** Renames a Workflow (the editor's top bar). The answer replaces the cached Workflow. */
export function useRenameWorkflowMutation(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => renameWorkflow(id, name),
    onSuccess: (workflow) => {
      queryClient.setQueryData(workflowKey(id), workflow);
      void queryClient.invalidateQueries({
        queryKey: workflowsKey,
        exact: true,
      });
    },
  });
}

/** Autosave. Each save puts the server's copy into the cache, so the next visit starts from it. */
export function useSaveDraftMutation(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (draft: Draft) => saveWorkflowDraft(id, draft),
    onSuccess: (workflow) =>
      queryClient.setQueryData(workflowKey(id), workflow),
  });
}

export function usePublishMutation(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => publishWorkflow(id),
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: workflowKey(id) }),
  });
}

/** The published Versions, newest first, one page at a time. */
export function useVersionsQuery(id: string) {
  return useInfiniteQuery({
    queryKey: versionsKey(id),
    queryFn: ({ pageParam }) => listVersions(id, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
  });
}

/** Rolling back moves the active Version, so the Workflow and its versions are read again. */
export function useRollbackMutation(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (versionId: string) => rollbackWorkflow(id, versionId),
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: workflowKey(id) }),
  });
}

/** The Body Workflows that a publish would move on. Refreshed after each publish or rollback. */
export function useBodyUpdatesQuery(id: string) {
  return useQuery({
    queryKey: bodyUpdatesKey(id),
    queryFn: () => listBodyUpdates(id),
  });
}
