import {
  type QueryClient,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  cancelRun,
  getRun,
  getRunVersion,
  listDeadLetter,
  listRunSteps,
  listRuns,
  listStepAttempts,
  listWorkflowRuns,
  type RunDetail,
  type RunFilters,
  type RunStepDetail,
  replayRun,
  rerunRun,
  startTestRun,
} from "../runs";
import type { Page, Run } from "../types";

// Runs, Test Runs, Run history and the Failed runs (dead-letter) list. Owner of the module: the
// run views ticket (06).

export function isRunFinished(status: Run["status"]): boolean {
  return (
    status === "succeeded" || status === "failed" || status === "cancelled"
  );
}

/** A Run and its Steps, read together. */
export interface RunSnapshot {
  run: RunDetail;
  steps: RunStepDetail[];
}

export const workflowRunsKey = (workflowId: string) =>
  ["workflow-runs", workflowId] as const;

/** Starts a Test Run of the stored Draft and refreshes the Workflow's Runs. */
export function useStartTestRunMutation(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: Record<string, unknown>) => startTestRun(id, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: workflowRunsKey(id) });
      void queryClient.invalidateQueries({ queryKey: runHistoryKey });
    },
  });
}

export const runHistoryKey = ["run-history"] as const;
export const deadLetterKey = ["dead-letter"] as const;
/** Every Run view and timeline, whichever Run they show: a decision moves a Run's Step. */
export const runViewsKey = ["run-view"] as const;
export const runTimelinesKey = ["run-timeline"] as const;

export function runViewKey(runId: string) {
  return ["run-view", runId] as const;
}

export function runTimelineKey(runId: string) {
  return ["run-timeline", runId] as const;
}

export function stepAttemptsKey(runId: string, stepId: string) {
  return ["run-attempts", runId, stepId] as const;
}

/**
 * A Run with its Steps, read once per visit. The live view keeps it current over SSE. A null id
 * reads nothing (the editor has no Run shown). The Run is read first and the Steps after it, so a
 * Run that reads as finished has its last Steps in the same snapshot.
 */
export function useRunViewQuery(runId: string | null) {
  return useQuery({
    queryKey: runViewKey(runId ?? ""),
    enabled: runId !== null,
    queryFn: async (): Promise<RunSnapshot> => {
      if (runId === null) throw new Error("No run to read");
      const run = await getRun(runId);
      const { items } = await listRunSteps(runId);
      return { run, steps: items };
    },
  });
}

/** The Runs of one Workflow, newest first, for the editor's Runs tab. */
export function useWorkflowRunsQuery(workflowId: string, enabled: boolean) {
  return useInfiniteQuery({
    queryKey: [...workflowRunsKey(workflowId), "list"] as const,
    enabled,
    // A Run may start from a Trigger while the tab is open, so it re-reads now and then.
    refetchInterval: enabled ? 5000 : false,
    queryFn: ({ pageParam }) =>
      listWorkflowRuns(workflowId, { cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
  });
}

/** The newest Run of a Workflow, or null when it has none. It is the editor's "last Run". */
export function useLatestRunQuery(workflowId: string) {
  return useQuery({
    queryKey: [...workflowRunsKey(workflowId), "latest"] as const,
    queryFn: async () =>
      (await listWorkflowRuns(workflowId, { limit: 1 })).items[0] ?? null,
  });
}

/**
 * The published Version a Run was pinned to, with its graph. A Test Run's hidden Version is not
 * served, so ask only for the others; a failure leaves the editor to show the Draft instead.
 */
export function useRunVersionQuery(
  workflowId: string,
  versionId: string | null,
) {
  return useQuery({
    queryKey: ["run-version", workflowId, versionId] as const,
    enabled: versionId !== null,
    retry: false,
    staleTime: Number.POSITIVE_INFINITY,
    queryFn: () => {
      if (versionId === null) throw new Error("No version to read");
      return getRunVersion(workflowId, versionId);
    },
  });
}

/**
 * The Child Runs a parent Run started on one Body Workflow (Loop and Sub-workflow Nodes). The API
 * has no "children of a Run" route yet, so this lists the Body Workflow's child Runs and keeps the
 * ones whose parent is this Run. `active` re-reads while the parent Run is still going.
 */
export function childRunsQueryOptions(
  bodyWorkflowId: string,
  parentRunId: string,
  active: boolean,
) {
  return {
    queryKey: ["child-runs", bodyWorkflowId, parentRunId] as const,
    refetchInterval: active ? 2000 : (false as const),
    retry: false,
    queryFn: async (): Promise<RunDetail[]> => {
      const found: RunDetail[] = [];
      let cursor: string | null = null;
      // Newest first, and a parent's children are recent: three pages of 200 cover a big Loop.
      for (let pageNo = 0; pageNo < 3; pageNo += 1) {
        const page: Page<RunDetail> = await listWorkflowRuns(bodyWorkflowId, {
          cursor,
          limit: 200,
          triggerKind: "child",
        });
        found.push(
          ...page.items.filter((item) => item.parent_run_id === parentRunId),
        );
        cursor = page.next_cursor;
        if (cursor === null) break;
      }
      return found;
    },
  };
}

/** The Run history across Workflows, newest first, one page at a time. */
export function useRunHistoryQuery(filters: RunFilters) {
  return useInfiniteQuery({
    queryKey: [...runHistoryKey, filters] as const,
    queryFn: ({ pageParam }) => listRuns(filters, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
  });
}

/** The Attempts of one Step. Read only when the Step is opened, so a Run's list stays small. */
export function useStepAttemptsQuery(
  runId: string,
  stepId: string,
  enabled: boolean,
) {
  return useQuery({
    queryKey: stepAttemptsKey(runId, stepId),
    queryFn: async () => (await listStepAttempts(runId, stepId)).items,
    enabled,
  });
}

export function useDeadLetterQuery() {
  return useInfiniteQuery({
    queryKey: deadLetterKey,
    queryFn: ({ pageParam }) => listDeadLetter(pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
  });
}

/** Refreshes what a Run action changed: the history, the Run's own view and the Failed runs list. */
function invalidateRunState(queryClient: QueryClient, runId: string) {
  void queryClient.invalidateQueries({ queryKey: runHistoryKey });
  void queryClient.invalidateQueries({ queryKey: runViewKey(runId) });
  void queryClient.invalidateQueries({ queryKey: deadLetterKey });
}

export function useCancelRunMutation(runId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => cancelRun(runId),
    onSettled: () => invalidateRunState(queryClient, runId),
  });
}

/** Replay and Re-run answer with the new Run; the page navigates to it. */
export function useReplayRunMutation(runId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (fromNodeKey: string | null) => replayRun(runId, fromNodeKey),
    onSettled: () => invalidateRunState(queryClient, runId),
  });
}

export function useRerunRunMutation(runId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => rerunRun(runId),
    onSettled: () => invalidateRunState(queryClient, runId),
  });
}
