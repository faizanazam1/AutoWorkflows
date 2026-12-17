import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { pickFreeName } from "../../home/names";
import type { Draft, Workflow } from "../types";
import {
  archiveWorkflow,
  createFromStarter,
  createWorkflow,
  disableWorkflow,
  duplicateWorkflow,
  enableWorkflow,
  exportWorkflow,
  getVersion,
  getWorkflow,
  importWorkflow,
  listBodyUpdates,
  listOverview,
  listStarters,
  listVersions,
  listWorkflows,
  publishWorkflow,
  renameWorkflow,
  rollbackWorkflow,
  saveWorkflowDraft,
} from "../workflows";

// Workflow list and detail, Draft saving, Publish, Versions, and the dashboard: the overview,
// Starter workflows, import, export and duplicate. Owner of the module: ticket 07.

/** The name a blank Workflow starts with; a number is added when it is taken. */
export const BLANK_WORKFLOW_NAME = "My workflow";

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
function useWorkflowMutation<TVariables, TData = unknown>(
  action: (variables: TVariables) => Promise<TData>,
) {
  const queryClient = useQueryClient();
  return useMutation<TData, Error, TVariables>({
    mutationFn: action,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: workflowsKey }),
  });
}

export function useCreateWorkflow() {
  return useWorkflowMutation((name: string) => createWorkflow(name));
}

/** Enables or disables a Workflow. Takes any row with an id and an enabled flag. */
export function useToggleWorkflow() {
  return useWorkflowMutation((workflow: Pick<Workflow, "id" | "enabled">) =>
    workflow.enabled
      ? disableWorkflow(workflow.id)
      : enableWorkflow(workflow.id),
  );
}

export function useArchiveWorkflow() {
  return useWorkflowMutation((workflow: Pick<Workflow, "id">) =>
    archiveWorkflow(workflow.id),
  );
}

/** The dashboard's rows for one search (`q`, empty for all), one page at a time, newest first. */
export function overviewKey(q: string) {
  return ["workflows", "overview", q] as const;
}

export function useOverviewQuery(q: string) {
  return useInfiniteQuery({
    queryKey: overviewKey(q),
    queryFn: ({ pageParam }) => listOverview({ q, cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
  });
}

/** The names of every Workflow whose name contains `q`, read through all the pages. */
async function namesContaining(q: string): Promise<string[]> {
  const names: string[] = [];
  let cursor: string | null = null;
  do {
    const page = await listOverview({ q, cursor, limit: 100 });
    names.push(...page.items.map((item) => item.name));
    cursor = page.next_cursor;
  } while (cursor !== null);
  return names;
}

/**
 * "New workflow": an empty Workflow with no naming form first. It is named "My workflow", or
 * "My workflow <n>" when that name is taken. The caller opens the editor on success.
 */
export function useCreateBlankWorkflow() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      const taken = await namesContaining(BLANK_WORKFLOW_NAME);
      return createWorkflow(pickFreeName(BLANK_WORKFLOW_NAME, taken));
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: workflowsKey }),
  });
}

export function useDuplicateWorkflow() {
  return useWorkflowMutation(({ id, name }: { id: string; name: string }) =>
    duplicateWorkflow(id, name),
  );
}

export function useImportWorkflow() {
  return useWorkflowMutation((document: Record<string, unknown>) =>
    importWorkflow(document),
  );
}

/** Exports a Workflow. The caller saves the document it gets back. */
export function useExportWorkflow() {
  return useMutation({
    mutationFn: (id: string) => exportWorkflow(id),
  });
}

/** The Starter workflows gallery. The list does not change while the server runs, so it is kept. */
export function useStartersQuery() {
  return useQuery({
    queryKey: ["starters"] as const,
    queryFn: listStarters,
    staleTime: Number.POSITIVE_INFINITY,
  });
}

export function useCreateFromStarterMutation() {
  return useWorkflowMutation((key: string) => createFromStarter(key));
}

/** One published Version with its graph, read when the Versions page shows it. */
export function useVersionDetailQuery(
  workflowId: string,
  versionId: string,
  enabled: boolean,
) {
  return useQuery({
    queryKey: [...versionsKey(workflowId), versionId] as const,
    queryFn: () => getVersion(workflowId, versionId),
    enabled,
  });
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
