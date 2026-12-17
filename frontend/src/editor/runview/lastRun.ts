/**
 * The last Run's Step data, for the panel's input and output panes and for Template autocomplete.
 *
 * "The last Run" is the Run on the canvas when one is shown, otherwise the Workflow's newest Run
 * (so the data stays after an edit cleared the overlay, and after a reload).
 */
import { useMemo } from "react";
import {
  useLatestRunQuery,
  useRunViewQuery,
  useStepAttemptsQuery,
} from "../../api/queries/runs";
import { nodeStatusFromStep } from "../nodeStatus";
import type { LastRunStep } from "../seams";
import { useEditor, useEditorState } from "../store/EditorProvider";

const NO_STEPS: Readonly<Record<string, LastRunStep>> = Object.freeze({});
const NO_ATTEMPTS: LastRunStep["attempts"] = Object.freeze([]);

/** The Run whose data the editor shows: the one on the canvas, else the newest. */
function useLastRunId(): string | null {
  const { workflowId } = useEditor();
  const shown = useEditorState((state) => state.overlay?.runId ?? null);
  const latest = useLatestRunQuery(workflowId);
  return shown ?? latest.data?.id ?? null;
}

/**
 * The latest Step of every Node that has run, by Node key. Stable (same object) when empty. Each
 * Step's `attempts` is empty here: `useLastRunStep` reads the Attempts of one Node.
 */
export function useLastRunSteps(): Readonly<Record<string, LastRunStep>> {
  const runId = useLastRunId();
  const view = useRunViewQuery(runId);
  const steps = view.data?.steps;
  return useMemo(() => {
    if (runId === null || !steps || steps.length === 0) return NO_STEPS;
    const byKey: Record<string, LastRunStep> = {};
    for (const step of steps) {
      byKey[step.node_key] = {
        nodeKey: step.node_key,
        runId,
        status: nodeStatusFromStep(step.status),
        input: step.input,
        output: step.output,
        error: step.error,
        attempts: NO_ATTEMPTS,
      };
    }
    return byKey;
  }, [runId, steps]);
}

/** The latest Step of one Node, with its Attempts, or undefined when it has not run. */
export function useLastRunStep(
  nodeKey: string | null,
): LastRunStep | undefined {
  const runId = useLastRunId();
  const view = useRunViewQuery(runId);
  const step =
    nodeKey === null
      ? undefined
      : view.data?.steps.find((candidate) => candidate.node_key === nodeKey);
  const attempts = useStepAttemptsQuery(
    runId ?? "",
    step?.id ?? "",
    runId !== null && step !== undefined,
  );
  return useMemo(() => {
    if (runId === null || step === undefined) return undefined;
    return {
      nodeKey: step.node_key,
      runId,
      status: nodeStatusFromStep(step.status),
      input: step.input,
      output: step.output,
      error: step.error,
      attempts: attempts.data ?? NO_ATTEMPTS,
    };
  }, [runId, step, attempts.data]);
}
