import { ExternalLink, Play } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { toApiError, type ValidationIssue } from "../../api/client";
import {
  isRunFinished,
  useRunSnapshotQuery,
  useStartTestRunMutation,
} from "../../api/queries/runs";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Label, Textarea } from "../../components/ui/input";
import { nodeStatusFromStep } from "../nodeStatus";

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
    <section
      aria-label="Test run"
      className="max-h-[50vh] overflow-y-auto rounded-xl border border-border bg-card/95 p-3 shadow-pop backdrop-blur"
    >
      <div className="flex items-end gap-3">
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <Label htmlFor="test-payload">Test payload (JSON object)</Label>
          <Textarea
            id="test-payload"
            rows={2}
            className="min-h-0"
            value={payloadText}
            onChange={(event) => setPayloadText(event.target.value)}
          />
        </div>
        <Button onClick={() => void startRun()} disabled={start.isPending}>
          <Play />
          {start.isPending ? "Starting…" : "Test run"}
        </Button>
      </div>

      {notice && (
        <p
          role={notice.tone}
          className={
            notice.tone === "alert"
              ? "mt-2 text-sm text-danger"
              : "mt-2 text-sm text-success"
          }
        >
          {notice.text}
        </p>
      )}

      {runId && (
        <Link
          to={`/runs/${runId}`}
          className="mt-2 inline-flex items-center gap-1 text-sm text-brand hover:underline"
        >
          Open run <ExternalLink className="size-3.5" />
        </Link>
      )}

      {data && (
        <div className="mt-3 border-t border-border pt-3">
          <p role="status" className="text-sm font-medium">
            Test run {data.run.status}
            {data.run.failure_reason ? `: ${data.run.failure_reason}` : ""}
            {finished ? "" : " (updating…)"}
          </p>
          <ol aria-label="Test run steps" className="mt-2 space-y-2">
            {data.steps.map((step) => (
              <li key={step.id} className="text-sm">
                <div className="flex items-center gap-2">
                  <strong className="font-medium">{step.node_key}</strong>
                  <span className="text-muted-foreground">
                    ({step.node_type}):
                  </span>
                  <Badge
                    variant={
                      step.status === "failed"
                        ? "danger"
                        : step.status === "succeeded"
                          ? "success"
                          : nodeStatusFromStep(step.status) === "running"
                            ? "info"
                            : "default"
                    }
                  >
                    {step.status}
                  </Badge>
                </div>
                {show(step.output) && (
                  <pre className="mt-1 max-h-32 overflow-auto rounded-md bg-muted p-2 text-xs">
                    {show(step.output)}
                  </pre>
                )}
                {show(step.error) && (
                  <pre
                    role="alert"
                    className="mt-1 max-h-32 overflow-auto rounded-md bg-danger/10 p-2 text-xs text-danger"
                  >
                    {show(step.error)}
                  </pre>
                )}
              </li>
            ))}
          </ol>
        </div>
      )}
    </section>
  );
}
