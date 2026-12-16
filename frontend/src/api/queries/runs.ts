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
  listDeadLetter,
  listRunSteps,
  listRuns,
  listStepAttempts,
  type RunFilters,
  replayRun,
  rerunRun,
  startTestRun,
} from "../runs";
import type { Run, RunStep } from "../types";

// Runs, Test Runs, Run history and the Failed runs (dead-letter) list. Owner of the module: the
// run views ticket (06).

/** How often a Test Run's status is read until it finishes, until the live stream replaces it. */
export const TEST_RUN_POLL_MS = 1000;

export function isRunFinished(status: Run["status"]): boolean {
  return (
    status === "succeeded" || status === "failed" || status === "cancelled"
  );
}

/** A Run and its Steps, read together. */
export interface RunSnapshot {
  run: Run;
  steps: RunStep[];
}

export function useStartTestRunMutation(id: string) {
  return useMutation({
    mutationFn: (payload: Record<string, unknown>) => startTestRun(id, payload),
  });
}

/**
 * One Run with its Steps, polled once a second until the Run finishes. The Run is read first and
 * the Steps after it, so a Run that reads as finished has its last Steps in the same snapshot.
 */
export function useRunSnapshotQuery(runId: string | null) {
  return useQuery({
    queryKey: ["runs", runId] as const,
    enabled: runId !== null,
    queryFn: async (): Promise<RunSnapshot> => {
      if (runId === null) throw new Error("No run to read");
      const run = await getRun(runId);
      const { items } = await listRunSteps(runId);
      return { run, steps: items };
    },
    refetchInterval: (query) => {
      const snapshot = query.state.data;
      return snapshot && isRunFinished(snapshot.run.status)
        ? false
        : TEST_RUN_POLL_MS;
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

/** A Run with its Steps, read once per visit. The live view keeps it current over SSE. */
export function useRunViewQuery(runId: string) {
  return useQuery({
    queryKey: runViewKey(runId),
    queryFn: async (): Promise<RunSnapshot> => {
      const run = await getRun(runId);
      const { items } = await listRunSteps(runId);
      return { run, steps: items };
    },
  });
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
