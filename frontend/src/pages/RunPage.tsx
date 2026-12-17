import {
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  ExternalLink,
} from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { toApiError } from "../api/client";
import {
  useCancelRunMutation,
  useReplayRunMutation,
  useRerunRunMutation,
  useRunViewQuery,
  useStepAttemptsQuery,
} from "../api/queries/runs";
import { useRunStream } from "../api/runStream";
import type { RunEvent, RunStep, StepAttempt } from "../api/types";
import { ErrorNote, LoadingNote, Page } from "../components/page";
import { StatusBadge } from "../components/StatusBadge";
import { Button } from "../components/ui/button";
import { Label } from "../components/ui/input";
import { NativeSelect } from "../components/ui/native-select";
import { durationText, errorSummary, prettyJson, timeText } from "./runFormat";

const FINISHED = new Set(["succeeded", "failed", "cancelled"]);
const STREAM_LABEL = {
  connecting: "Connecting…",
  live: "Live",
  reconnecting: "Reconnecting…",
  ended: "Finished",
} as const;

/** One line of the timeline. */
function describe(event: RunEvent): string {
  if (event.kind === "run_status") {
    const reason =
      typeof event.data.failure_reason === "string"
        ? `: ${event.data.failure_reason}`
        : "";
    return `Run ${String(event.data.status)}${reason}`;
  }
  if (event.kind === "step_status") {
    const attempt = event.attempt === null ? "" : ` (attempt ${event.attempt})`;
    return `${event.node_key ?? "Step"}${attempt}: ${String(event.data.status)}`;
  }
  return `${event.node_key ?? "Log"}: ${String(event.data.message ?? "")}`;
}

function AttemptList({ attempts }: { attempts: StepAttempt[] }) {
  if (attempts.length === 0) {
    return <p className="text-sm text-muted-foreground">No attempts yet.</p>;
  }
  return (
    <ol aria-label="Attempts" className="mt-2 space-y-1 text-sm">
      {attempts.map((attempt) => (
        <li key={attempt.attempt_no}>
          Attempt {attempt.attempt_no}: {attempt.outcome ?? "running"}
          {attempt.error_class && <> · error class {attempt.error_class}</>}
          {attempt.message && <> · {attempt.message}</>}
          <span className="text-muted-foreground">
            {" "}
            started {timeText(attempt.started_at)}
            {attempt.finished_at &&
              `, finished ${timeText(attempt.finished_at)}`}
          </span>
        </li>
      ))}
    </ol>
  );
}

function DataBlock({ label, value }: { label: string; value: string }) {
  return (
    <div className="mt-3">
      <h4 className="mb-1 text-xs font-medium text-muted-foreground">
        {label}
      </h4>
      <pre className="max-h-64 overflow-auto rounded-md bg-muted p-3 text-xs">
        {value}
      </pre>
    </div>
  );
}

/** A Step, with its input, output and error, and its Attempts read when opened. */
function StepItem({ runId, step }: { runId: string; step: RunStep }) {
  const [open, setOpen] = useState(false);
  const attempts = useStepAttemptsQuery(runId, step.id, open);
  const input = prettyJson(step.input);
  const output = prettyJson(step.output);
  const error = prettyJson(step.error);
  return (
    <li className="rounded-xl border border-border bg-card p-4">
      <div className="flex items-center gap-3">
        <h3 className="font-medium">
          {step.node_key}{" "}
          <span className="font-normal text-muted-foreground">
            ({step.node_type})
          </span>
        </h3>
        <StatusBadge status={step.status} />
      </div>
      <p className="mt-1 text-sm text-muted-foreground">
        Status: <span className="step-status">{step.status}</span>
        {step.emitted_port && <> · emitted {step.emitted_port}</>}
        {step.attempt > 0 && <> · attempt {step.attempt}</>}
      </p>
      {step.node_type === "approval" && step.status === "waiting" && (
        <p className="mt-2 text-sm">
          <Link to="/approvals" className="text-brand hover:underline">
            Review the pending approval
          </Link>
        </p>
      )}
      {input && <DataBlock label="Input" value={input} />}
      {output && <DataBlock label="Output" value={output} />}
      {error && (
        <div className="mt-3">
          <h4 className="mb-1 text-xs font-medium text-muted-foreground">
            Error
          </h4>
          <pre
            role="alert"
            className="max-h-64 overflow-auto rounded-md bg-danger/10 p-3 text-xs text-danger"
          >
            {error}
          </pre>
          {errorSummary(step.error) && (
            <p className="mt-1 text-sm">{errorSummary(step.error)}</p>
          )}
        </div>
      )}
      <Button
        variant="ghost"
        size="sm"
        className="mt-3"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {open ? <ChevronDown /> : <ChevronRight />}
        {open ? "Hide attempts" : "Show attempts"}
      </Button>
      {open && attempts.isPending && (
        <p className="text-sm text-muted-foreground">Loading attempts…</p>
      )}
      {open && attempts.error && (
        <p role="alert" className="text-sm text-danger">
          {toApiError(attempts.error).title}
        </p>
      )}
      {open && attempts.data && <AttemptList attempts={attempts.data} />}
    </li>
  );
}

/** One Run: its status and actions, the live timeline, and its Steps. */
export function RunPage() {
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const view = useRunViewQuery(runId);
  const stream = useRunStream(runId);
  const cancel = useCancelRunMutation(runId);
  const replay = useReplayRunMutation(runId);
  const rerun = useRerunRunMutation(runId);
  const [replayFrom, setReplayFrom] = useState("");

  if (view.isPending) {
    return (
      <Page>
        <LoadingNote>Loading run…</LoadingNote>
      </Page>
    );
  }
  if (view.error) {
    return (
      <Page>
        <ErrorNote>{toApiError(view.error).title}</ErrorNote>
      </Page>
    );
  }
  const { run, steps } = view.data;
  const finished = FINISHED.has(run.status);
  const failure = cancel.error ?? replay.error ?? rerun.error;
  const nodeKeys = [...new Set(steps.map((step) => step.node_key))];

  async function cancelRun() {
    if (
      !window.confirm(
        "Cancel this run? Its unfinished Steps will be cancelled.",
      )
    )
      return;
    await cancel.mutateAsync().catch(() => undefined);
  }

  async function replayRun() {
    const from = replayFrom === "" ? null : replayFrom;
    const where = from === null ? "from its failed Steps" : `from ${from}`;
    if (
      !window.confirm(
        `Replay this run ${where}? Steps before that point are reused.`,
      )
    )
      return;
    const next = await replay.mutateAsync(from).catch(() => null);
    if (next) navigate(`/runs/${next.id}`);
  }

  async function rerunRun() {
    if (
      !window.confirm(
        "Re-run this run with its original payload on the current version?",
      )
    )
      return;
    const next = await rerun.mutateAsync().catch(() => null);
    if (next) navigate(`/runs/${next.id}`);
  }

  return (
    <Page className="max-w-4xl">
      <Link
        to="/runs"
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-4" /> All runs
      </Link>
      <h1 className="mb-4 flex items-center gap-3 text-xl font-semibold tracking-tight">
        <span>
          Run{" "}
          <span className="font-mono text-base text-muted-foreground">
            {run.id.slice(0, 8)}
          </span>
        </span>
        <span className="run-status">
          <StatusBadge status={run.status} />
        </span>
      </h1>

      <dl className="mb-4 grid grid-cols-[auto_1fr] gap-x-6 gap-y-1.5 rounded-xl border border-border bg-card p-4 text-sm">
        <dt className="text-muted-foreground">Trigger</dt>
        <dd>{run.trigger_kind}</dd>
        <dt className="text-muted-foreground">Started</dt>
        <dd>{timeText(run.started_at ?? run.created_at)}</dd>
        <dt className="text-muted-foreground">Duration</dt>
        <dd>{durationText(run)}</dd>
        <dt className="text-muted-foreground">Workflow</dt>
        <dd>
          <Link
            to={`/workflows/${run.workflow_id}/edit`}
            className="inline-flex items-center gap-1 text-brand hover:underline"
          >
            Open workflow <ExternalLink className="size-3.5" />
          </Link>
          {" · "}
          <Link
            to={`/workflows/${run.workflow_id}/edit?run=${run.id}`}
            className="text-brand hover:underline"
          >
            View on canvas
          </Link>
        </dd>
        {run.parent_run_id && (
          <>
            <dt className="text-muted-foreground">Child of</dt>
            <dd>
              <Link
                to={`/runs/${run.parent_run_id}`}
                className="text-brand hover:underline"
              >
                {run.parent_run_id}
              </Link>
            </dd>
          </>
        )}
        {run.replay_of_run_id && (
          <>
            <dt className="text-muted-foreground">Replay of</dt>
            <dd>
              <Link
                to={`/runs/${run.replay_of_run_id}`}
                className="text-brand hover:underline"
              >
                {run.replay_of_run_id}
              </Link>
            </dd>
          </>
        )}
        {run.rerun_of_run_id && (
          <>
            <dt className="text-muted-foreground">Re-run of</dt>
            <dd>
              <Link
                to={`/runs/${run.rerun_of_run_id}`}
                className="text-brand hover:underline"
              >
                {run.rerun_of_run_id}
              </Link>
            </dd>
          </>
        )}
      </dl>
      {run.failure_reason && <ErrorNote>{run.failure_reason}</ErrorNote>}

      <div className="mb-4 flex flex-wrap items-end gap-3">
        {!finished && (
          <Button
            variant="outline"
            onClick={() => void cancelRun()}
            disabled={cancel.isPending}
          >
            Cancel run
          </Button>
        )}
        {(run.status === "failed" || run.status === "cancelled") && (
          <>
            <div className="flex w-56 flex-col gap-1.5">
              <Label htmlFor="replay-from">Replay from</Label>
              <NativeSelect
                id="replay-from"
                value={replayFrom}
                onChange={(event) => setReplayFrom(event.target.value)}
              >
                <option value="">Failed steps (default)</option>
                {nodeKeys.map((key) => (
                  <option key={key} value={key}>
                    {key}
                  </option>
                ))}
              </NativeSelect>
            </div>
            <Button
              onClick={() => void replayRun()}
              disabled={replay.isPending}
            >
              Replay run
            </Button>
          </>
        )}
        {finished && (
          <Button
            variant="outline"
            onClick={() => void rerunRun()}
            disabled={rerun.isPending}
          >
            Re-run
          </Button>
        )}
      </div>
      {failure && <ErrorNote>{toApiError(failure).title}</ErrorNote>}

      <h2 className="mt-6 mb-2 text-sm font-semibold">Timeline</h2>
      <p role="status" className="mb-2 text-xs text-muted-foreground">
        {STREAM_LABEL[stream.state]}
      </p>
      {stream.events.length === 0 ? (
        <p className="text-sm text-muted-foreground">No events yet.</p>
      ) : (
        <ol
          aria-label="Timeline"
          className="space-y-1 rounded-xl border border-border bg-card p-4 text-sm"
        >
          {stream.events.map((event: RunEvent) => (
            <li key={event.seq}>
              <span className="text-muted-foreground">
                {timeText(event.created_at)}
              </span>{" "}
              {describe(event)}
            </li>
          ))}
        </ol>
      )}

      <h2 className="mt-6 mb-2 text-sm font-semibold">Steps</h2>
      {steps.length === 0 && (
        <p className="text-sm text-muted-foreground">No steps yet.</p>
      )}
      <ol className="space-y-3" aria-label="Steps">
        {steps.map((step) => (
          <StepItem key={step.id} runId={runId} step={step} />
        ))}
      </ol>
    </Page>
  );
}
