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
import type { Account, Workflow } from "./types";
import {
  archiveWorkflow,
  createWorkflow,
  disableWorkflow,
  enableWorkflow,
  listWorkflows,
} from "./workflows";

export const accountKey = ["auth", "me"] as const;
export const workflowsKey = ["workflows"] as const;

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
