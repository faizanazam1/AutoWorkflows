import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { toApiError } from "../api/client";
import {
  useCancelRunMutation,
  useReplayRunMutation,
  useRerunRunMutation,
  useRunViewQuery,
  useStepAttemptsQuery,
} from "../api/queries";
import { useRunStream } from "../api/runStream";
import type { RunEvent, RunStep, StepAttempt } from "../api/types";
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
  if (attempts.length === 0) return <p>No attempts yet.</p>;
  return (
    <ol aria-label="Attempts">
      {attempts.map((attempt) => (
        <li key={attempt.attempt_no}>
          Attempt {attempt.attempt_no}: {attempt.outcome ?? "running"}
          {attempt.error_class && <> · error class {attempt.error_class}</>}
          {attempt.message && <> · {attempt.message}</>}
          <span className="muted">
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

/** A Step, with its input, output and error, and its Attempts read when opened. */
function StepItem({ runId, step }: { runId: string; step: RunStep }) {
  const [open, setOpen] = useState(false);
  const attempts = useStepAttemptsQuery(runId, step.id, open);
  const input = prettyJson(step.input);
  const output = prettyJson(step.output);
  const error = prettyJson(step.error);
  return (
    <li className="step">
      <h3>
        {step.node_key} <span className="muted">({step.node_type})</span>
      </h3>
      <p>
        Status: <span className="step-status">{step.status}</span>
        {step.emitted_port && <> · emitted {step.emitted_port}</>}
        {step.attempt > 0 && <> · attempt {step.attempt}</>}
      </p>
      {step.node_type === "approval" && step.status === "waiting" && (
        <p>
          <Link to="/approvals">Review the pending approval</Link>
        </p>
      )}
      {input && (
        <>
          <h4>Input</h4>
          <pre>{input}</pre>
        </>
      )}
      {output && (
        <>
          <h4>Output</h4>
          <pre>{output}</pre>
        </>
      )}
      {error && (
        <>
          <h4>Error</h4>
          <pre role="alert">{error}</pre>
          {errorSummary(step.error) && <p>{errorSummary(step.error)}</p>}
        </>
      )}
      <button
        type="button"
        className="secondary"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {open ? "Hide attempts" : "Show attempts"}
      </button>
      {open && attempts.isPending && <p>Loading attempts…</p>}
      {open && attempts.error && (
        <p role="alert">{toApiError(attempts.error).title}</p>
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

  if (view.isPending) return <p>Loading run…</p>;
  if (view.error) return <p role="alert">{toApiError(view.error).title}</p>;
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
    <section>
      <p>
        <Link to="/runs">All runs</Link>
      </p>
      <h1>
        Run <span className="muted">{run.id.slice(0, 8)}</span>{" "}
        <span className="run-status">{run.status}</span>
      </h1>

      <dl className="run-meta">
        <dt>Trigger</dt>
        <dd>{run.trigger_kind}</dd>
        <dt>Started</dt>
        <dd>{timeText(run.started_at ?? run.created_at)}</dd>
        <dt>Duration</dt>
        <dd>{durationText(run)}</dd>
        <dt>Workflow</dt>
        <dd>
          <Link to={`/workflows/${run.workflow_id}/edit`}>Open workflow</Link>
        </dd>
        {run.replay_of_run_id && (
          <>
            <dt>Replay of</dt>
            <dd>
              <Link to={`/runs/${run.replay_of_run_id}`}>
                {run.replay_of_run_id}
              </Link>
            </dd>
          </>
        )}
        {run.rerun_of_run_id && (
          <>
            <dt>Re-run of</dt>
            <dd>
              <Link to={`/runs/${run.rerun_of_run_id}`}>
                {run.rerun_of_run_id}
              </Link>
            </dd>
          </>
        )}
      </dl>
      {run.failure_reason && <p role="alert">{run.failure_reason}</p>}

      <div className="run-actions">
        {!finished && (
          <button
            type="button"
            onClick={() => void cancelRun()}
            disabled={cancel.isPending}
          >
            Cancel run
          </button>
        )}
        {(run.status === "failed" || run.status === "cancelled") && (
          <>
            <label>
              Replay from
              <select
                value={replayFrom}
                onChange={(event) => setReplayFrom(event.target.value)}
              >
                <option value="">Failed steps (default)</option>
                {nodeKeys.map((key) => (
                  <option key={key} value={key}>
                    {key}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              onClick={() => void replayRun()}
              disabled={replay.isPending}
            >
              Replay run
            </button>
          </>
        )}
        {finished && (
          <button
            type="button"
            onClick={() => void rerunRun()}
            disabled={rerun.isPending}
          >
            Re-run
          </button>
        )}
      </div>
      {failure && <p role="alert">{toApiError(failure).title}</p>}

      <h2>Timeline</h2>
      <p role="status" className="stream-state">
        {STREAM_LABEL[stream.state]}
      </p>
      {stream.events.length === 0 ? (
        <p>No events yet.</p>
      ) : (
        <ol aria-label="Timeline">
          {stream.events.map((event: RunEvent) => (
            <li key={event.seq}>
              <span className="muted">{timeText(event.created_at)}</span>{" "}
              {describe(event)}
            </li>
          ))}
        </ol>
      )}

      <h2>Steps</h2>
      {steps.length === 0 && <p>No steps yet.</p>}
      <ol className="steps" aria-label="Steps">
        {steps.map((step) => (
          <StepItem key={step.id} runId={runId} step={step} />
        ))}
      </ol>
    </section>
  );
}
