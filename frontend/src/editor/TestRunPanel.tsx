import { useState } from "react";
import { Link } from "react-router";
import { toApiError, type ValidationIssue } from "../api/client";
import {
  isRunFinished,
  useRunSnapshotQuery,
  useStartTestRunMutation,
} from "../api/queries";

interface TestRunPanelProps {
  workflowId: string;
  /** Saves what is pending first, so the test runs the Draft on screen (Publish does the same). */
  flush: () => Promise<void>;
  /** Receives the Draft's problems when the server refuses the test run, to highlight them. */
  onProblems: (problems: ValidationIssue[]) => void;
}

interface Notice {
  tone: "status" | "alert";
  text: string;
}

/** The payload must be a JSON object, the same shape a manual Run takes. */
function parsePayload(text: string): Record<string, unknown> {
  let value: unknown;
  try {
    value = JSON.parse(text.trim() === "" ? "{}" : text);
  } catch {
    throw new Error("The payload is not valid JSON");
  }
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new Error("The payload must be a JSON object");
  }
  return value as Record<string, unknown>;
}

function show(value: unknown): string {
  return value === undefined || value === null
    ? ""
    : JSON.stringify(value, null, 2);
}

/**
 * Runs the stored Draft as a Test Run and shows its Steps as they finish. Each Test Run is a
 * hidden Version, so it never changes what is published. The live timeline is ticket 45; until
 * then the status is read once a second.
 */
export function TestRunPanel({
  workflowId,
  flush,
  onProblems,
}: TestRunPanelProps) {
  const [payloadText, setPayloadText] = useState("{}");
  const [runId, setRunId] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const start = useStartTestRunMutation(workflowId);
  const snapshot = useRunSnapshotQuery(runId);

  async function startRun() {
    setNotice(null);
    let payload: Record<string, unknown>;
    try {
      payload = parsePayload(payloadText);
    } catch (error) {
      setNotice({ tone: "alert", text: toApiError(error).title });
      return;
    }
    try {
      await flush();
      const run = await start.mutateAsync(payload);
      onProblems([]);
      setRunId(run.id);
    } catch (error) {
      const failure = toApiError(error);
      if (failure.errors.length > 0) onProblems(failure.errors);
      setNotice({ tone: "alert", text: failure.title });
    }
  }

  const data = snapshot.data;
  const finished = data ? isRunFinished(data.run.status) : false;

  return (
    <section className="test-run" aria-label="Test run">
      <div className="test-run__controls">
        <label>
          Test payload (JSON object)
          <textarea
            className="test-run__payload"
            rows={2}
            value={payloadText}
            onChange={(event) => setPayloadText(event.target.value)}
          />
        </label>
        <button
          type="button"
          onClick={() => void startRun()}
          disabled={start.isPending}
        >
          {start.isPending ? "Starting…" : "Test run"}
        </button>
      </div>

      {notice && (
        <p role={notice.tone} className="editor-notice">
          {notice.text}
        </p>
      )}

      {runId && <Link to={`/runs/${runId}`}>Open run</Link>}

      {data && (
        <div className="test-run__result">
          <p role="status">
            Test run {data.run.status}
            {data.run.failure_reason ? `: ${data.run.failure_reason}` : ""}
            {finished ? "" : " (updating…)"}
          </p>
          <ol aria-label="Test run steps">
            {data.steps.map((step) => (
              <li key={step.id}>
                <strong>{step.node_key}</strong> ({step.node_type}):{" "}
                {step.status}
                {show(step.output) && <pre>{show(step.output)}</pre>}
                {show(step.error) && <pre role="alert">{show(step.error)}</pre>}
              </li>
            ))}
          </ol>
        </div>
      )}
    </section>
  );
}
