import {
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
import { listNodeTypes } from "./nodeTypes";
import type { Account, Draft, Workflow } from "./types";
import {
  archiveWorkflow,
  createWorkflow,
  disableWorkflow,
  enableWorkflow,
  getWorkflow,
  listWorkflows,
  publishWorkflow,
  saveWorkflowDraft,
} from "./workflows";

export const accountKey = ["auth", "me"] as const;
export const workflowsKey = ["workflows"] as const;
export const nodeTypesKey = ["node-types"] as const;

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
