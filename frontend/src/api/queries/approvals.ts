import {
  useInfiniteQuery,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";
import { decideApproval, listPendingApprovals } from "../approvals";
import { runHistoryKey, runTimelinesKey, runViewsKey } from "./runs";

// Pending Approvals and the decision. Owner of the module: the run views ticket (06).

export const approvalsKey = ["approvals"] as const;

/** The pending approvals, newest first, one page at a time. */
export function useApprovalsQuery() {
  return useInfiniteQuery({
    queryKey: approvalsKey,
    queryFn: ({ pageParam }) => listPendingApprovals(pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor,
  });
}

/**
 * Approves or rejects a pending approval. A decision resumes its Run, so the approvals list, the
 * Run history and every Run view and timeline are refreshed, whether or not the decision worked.
 */
export function useDecideApprovalMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (variables: {
      approvalId: string;
      decision: "approve" | "reject";
      comment: string | null;
    }) =>
      decideApproval(
        variables.approvalId,
        variables.decision,
        variables.comment,
      ),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: approvalsKey });
      void queryClient.invalidateQueries({ queryKey: runHistoryKey });
      void queryClient.invalidateQueries({ queryKey: runViewsKey });
      void queryClient.invalidateQueries({ queryKey: runTimelinesKey });
    },
  });
}
