// Triggers of a Workflow (webhook, schedule, polling) and the manual Run. Owner of the module:
// the node panel and settings ticket (05). The fetchers are in `api/triggers.ts`.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createTrigger,
  deleteTrigger,
  listTriggers,
  rotateTrigger,
  startManualRun,
  type TriggerKind,
  updateTrigger,
} from "../triggers";

export function triggersKey(workflowId: string) {
  return ["workflows", workflowId, "triggers"] as const;
}

/** The Workflow's Triggers, newest first. */
export function useTriggersQuery(workflowId: string) {
  return useQuery({
    queryKey: triggersKey(workflowId),
    queryFn: () => listTriggers(workflowId),
  });
}

function useTriggerMutation<TVariables, TResult>(
  workflowId: string,
  action: (variables: TVariables) => Promise<TResult>,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: action,
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: triggersKey(workflowId) }),
  });
}

export function useCreateTrigger(workflowId: string) {
  return useTriggerMutation(
    workflowId,
    (variables: { kind: TriggerKind; config: Record<string, unknown> }) =>
      createTrigger(workflowId, variables),
  );
}

export function useUpdateTrigger(workflowId: string) {
  return useTriggerMutation(
    workflowId,
    (variables: { id: string; config: Record<string, unknown> }) =>
      updateTrigger(variables.id, variables.config),
  );
}

export function useDeleteTrigger(workflowId: string) {
  return useTriggerMutation(workflowId, (id: string) => deleteTrigger(id));
}

export function useRotateTrigger(workflowId: string) {
  return useTriggerMutation(workflowId, (id: string) => rotateTrigger(id));
}

/** Starts a manual Run of the published Version with the given payload. */
export function useManualRun(workflowId: string) {
  return useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      startManualRun(workflowId, payload),
  });
}
