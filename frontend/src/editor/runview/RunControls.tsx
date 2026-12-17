/**
 * Run controls in the editor's top bar: "Test workflow" (with an optional payload) and the Runs
 * tab, which lists this Workflow's Runs and plays one back on the canvas.
 */
import { ChevronDown, Loader2, Play } from "lucide-react";
import { useState } from "react";
import { toApiError } from "../../api/client";
import { useStartTestRunMutation } from "../../api/queries/runs";
import { Button } from "../../components/ui/button";
import { Label, Textarea } from "../../components/ui/input";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "../../components/ui/popover";
import { toast } from "../../components/ui/toast";
import { Hint } from "../../components/ui/tooltip";
import { useEditor } from "../store/EditorProvider";
import { RunsTab } from "./RunsTab";

/** The payload must be a JSON object, the same shape a manual Run takes. */
export function parsePayload(text: string): Record<string, unknown> {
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

export function RunControls() {
  const { store, workflowId } = useEditor();
  const start = useStartTestRunMutation(workflowId);
  const [payloadText, setPayloadText] = useState("{}");
  const [payloadOpen, setPayloadOpen] = useState(false);
  const [payloadError, setPayloadError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  /** Saves what is pending, starts a Test Run of the Draft and switches the canvas to playback. */
  async function testWorkflow() {
    let payload: Record<string, unknown>;
    try {
      payload = parsePayload(payloadText);
    } catch (error) {
      setPayloadError((error as Error).message);
      setPayloadOpen(true);
      return;
    }
    setPayloadError(null);
    setPayloadOpen(false);
    setStarting(true);
    try {
      await store.flush();
      const run = await start.mutateAsync(payload);
      store.setIssues([]);
      store.setOverlay({ runId: run.id, nodes: {}, edges: {} });
    } catch (error) {
      const failure = toApiError(error);
      if (failure.errors.length > 0) store.setIssues(failure.errors);
      toast.error(failure.title);
    } finally {
      setStarting(false);
    }
  }

  return (
    <div className="flex items-center gap-2" data-run-controls>
      <div className="flex items-center">
        <Button
          size="sm"
          className="rounded-r-none"
          disabled={starting}
          onClick={() => void testWorkflow()}
        >
          {starting ? <Loader2 className="animate-spin-slow" /> : <Play />}
          {starting ? "Starting…" : "Test workflow"}
        </Button>
        <Popover open={payloadOpen} onOpenChange={setPayloadOpen}>
          <Hint label="Test payload">
            <PopoverTrigger asChild>
              <Button
                size="sm"
                aria-label="Test payload"
                className="rounded-l-none border-l border-primary-foreground/25 px-1.5"
              >
                <ChevronDown />
              </Button>
            </PopoverTrigger>
          </Hint>
          <PopoverContent align="center" className="w-80">
            <div className="flex flex-col gap-2">
              <Label htmlFor="test-payload">Test payload (JSON object)</Label>
              <Textarea
                id="test-payload"
                rows={5}
                className="font-mono text-xs"
                value={payloadText}
                onChange={(event) => setPayloadText(event.target.value)}
              />
              {payloadError && (
                <p role="alert" className="text-xs text-danger">
                  {payloadError}
                </p>
              )}
              <Button size="sm" onClick={() => void testWorkflow()}>
                <Play /> Run test
              </Button>
            </div>
          </PopoverContent>
        </Popover>
      </div>

      <RunsTab />
    </div>
  );
}
