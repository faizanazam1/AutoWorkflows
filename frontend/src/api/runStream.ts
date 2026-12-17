/**
 * The live timeline of one Run, over Server-Sent Events (spec "SSE for a Run"). Each event's `id`
 * is its seq, so the browser resends the last one as Last-Event-ID when it retries on its own.
 * When the browser gives up (CLOSED), this hook opens a new stream with `after=<last seq>`, which
 * the server reads the same way. The stream ends with an `end` event once the Run is terminal.
 *
 * Events go into the query cache as they arrive: the timeline list, the Run's status and each
 * Step's status. Input, output and error come from the REST read, so a Step's change refreshes it.
 */
import {
  type QueryClient,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useEffect, useState } from "react";
import {
  type RunSnapshot,
  runTimelineKey,
  runViewKey,
  stepAttemptsKey,
} from "./queries/runs";
import type { RunEvent, RunStatus } from "./types";

export type StreamState = "connecting" | "live" | "reconnecting" | "ended";

const RETRY_MIN_MS = 1000;
const RETRY_MAX_MS = 30_000;
const EVENT_KINDS = ["run_status", "step_status", "log"] as const;

function lastSeq(queryClient: QueryClient, runId: string): number {
  const events =
    queryClient.getQueryData<RunEvent[]>(runTimelineKey(runId)) ?? [];
  return events.length === 0 ? 0 : events[events.length - 1].seq;
}

/** Puts one event into the cache: the timeline, then the Run or Step it changes. */
function record(
  queryClient: QueryClient,
  runId: string,
  event: RunEvent,
): void {
  queryClient.setQueryData<RunEvent[]>(runTimelineKey(runId), (old = []) =>
    old.some((known) => known.seq === event.seq) ? old : [...old, event],
  );
  if (event.kind === "run_status") {
    const status = event.data.status as RunStatus;
    queryClient.setQueryData<RunSnapshot>(runViewKey(runId), (old) =>
      old ? { ...old, run: { ...old.run, status } } : old,
    );
    return;
  }
  if (event.kind === "step_status" && event.step_id !== null) {
    const stepId = event.step_id;
    const status = String(event.data.status);
    queryClient.setQueryData<RunSnapshot>(runViewKey(runId), (old) =>
      old
        ? {
            ...old,
            steps: old.steps.map((step) =>
              step.id === stepId ? { ...step, status } : step,
            ),
          }
        : old,
    );
    // The Step's input, output and error are read again; its Attempts too, if they are open.
    void queryClient.invalidateQueries({ queryKey: runViewKey(runId) });
    void queryClient.invalidateQueries({
      queryKey: stepAttemptsKey(runId, stepId),
    });
  }
}

/**
 * Opens the stream of one Run and keeps it open while the hook is mounted (the server does not cut
 * it off). `enabled: false` opens nothing, for a Run that has already finished.
 */
export function useRunStream(
  runId: string,
  options: { enabled?: boolean } = {},
): {
  events: RunEvent[];
  state: StreamState;
} {
  const enabled = options.enabled ?? true;
  const queryClient = useQueryClient();
  const [state, setState] = useState<StreamState>("connecting");
  const timeline = useQuery({
    queryKey: runTimelineKey(runId),
    queryFn: () => [] as RunEvent[],
    staleTime: Number.POSITIVE_INFINITY,
  });

  useEffect(() => {
    if (!enabled) return;
    setState("connecting");
    let source: EventSource | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let delay = RETRY_MIN_MS;
    let finished = false;

    function finish() {
      finished = true;
      source?.close();
      setState("ended");
      void queryClient.invalidateQueries({ queryKey: runViewKey(runId) });
    }

    function connect() {
      const after = lastSeq(queryClient, runId);
      const current = new EventSource(
        `/api/v1/runs/${encodeURIComponent(runId)}/stream?after=${after}`,
      );
      source = current;
      current.onopen = () => {
        delay = RETRY_MIN_MS;
        setState("live");
      };
      for (const kind of EVENT_KINDS) {
        current.addEventListener(kind, (message) => {
          try {
            const event = JSON.parse(message.data) as RunEvent;
            if (typeof event.seq !== "number" || typeof event.kind !== "string")
              return;
            record(queryClient, runId, event);
          } catch {
            // A frame that is not JSON is not an event; the next one still arrives.
          }
        });
      }
      current.addEventListener("end", finish);
      current.onerror = () => {
        if (finished) return;
        setState("reconnecting");
        // The browser retries by itself while CONNECTING, and resends Last-Event-ID.
        if (current.readyState !== EventSource.CLOSED) return;
        source = null;
        retry = setTimeout(connect, delay);
        delay = Math.min(delay * 2, RETRY_MAX_MS);
      };
    }

    connect();
    return () => {
      finished = true;
      clearTimeout(retry);
      source?.close();
    };
  }, [queryClient, runId, enabled]);

  return { events: timeline.data ?? [], state };
}
