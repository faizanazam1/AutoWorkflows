import {
  type QueryClient,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  createGuest,
  getMe,
  login,
  logout,
  logoutEverywhere,
  resendVerification,
  signup,
} from "./auth";
import { listCredentials } from "./credentials";
import { listNodeTypes } from "./nodeTypes";
import {
  cancelRun,
  listDeadLetter,
  listRuns,
  listStepAttempts,
  type RunFilters,
  replayRun,
  rerunRun,
} from "./runs";
import type { Account, Draft, Run, RunStep, Workflow } from "./types";
import {
  archiveWorkflow,
  createWorkflow,
  disableWorkflow,
  enableWorkflow,
  getRun,
  getWorkflow,
  listRunSteps,
  listWorkflows,
  publishWorkflow,
  saveWorkflowDraft,
  startTestRun,
} from "./workflows";

export const accountKey = ["auth", "me"] as const;
export const workflowsKey = ["workflows"] as const;
export const nodeTypesKey = ["node-types"] as const;
export const credentialsKey = ["credentials"] as const;

export function workflowKey(id: string) {
  return ["workflows", id] as const;
}

export function useAccountQuery() {
  return useQuery({ queryKey: accountKey, queryFn: getMe });
}

export function useWorkflowsQuery() {
  return useInfiniteQuery({
    queryKey: workflowsKey,
    queryFn: ({ pageParam }) => listWorkflows(pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
  });
}

/** Auth actions. A successful sign-in puts the account straight into the cache. */
export function useLogin() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ email, password }: { email: string; password: string }) =>
      login(email, password),
    onSuccess: (account) => queryClient.setQueryData(accountKey, account),
  });
}

export function useSignup() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ email, password }: { email: string; password: string }) =>
      signup(email, password),
    onSuccess: (account) => queryClient.setQueryData(accountKey, account),
  });
}

export function useGuest() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: createGuest,
    onSuccess: (account: Account) =>
      queryClient.setQueryData(accountKey, account),
  });
}

/** Ending a session drops every cached answer, so the next user never sees this one's data. */
export function useLogout() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: logout,
    onSettled: () => queryClient.clear(),
  });
}

export function useLogoutEverywhere() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: logoutEverywhere,
    onSettled: () => queryClient.clear(),
  });
}

export function useResendVerification() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: resendVerification,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: accountKey }),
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

/** The Node catalog. It only changes when the server is deployed, so it is kept for the session. */
export function useNodeTypesQuery() {
  return useQuery({
    queryKey: nodeTypesKey,
    queryFn: listNodeTypes,
    staleTime: Number.POSITIVE_INFINITY,
  });
}

/** The Workspace's credentials, for the credential picker. Only metadata is read. */
export function useCredentialsQuery() {
  return useQuery({ queryKey: credentialsKey, queryFn: listCredentials });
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

/** How often a Test Run's status is read until it finishes. The live timeline (ticket 45) replaces this. */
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

/** Refreshes what a Run action changed: the history, the Run's own view and the dead-letter queue. */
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
