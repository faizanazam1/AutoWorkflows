import { AlertTriangle, Trash2 } from "lucide-react";
import { type KeyboardEvent, useMemo, useState } from "react";
import type { ValidationIssue } from "../../api/client";
import type { DraftNode } from "../../api/types";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { NativeSelect } from "../../components/ui/native-select";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "../../components/ui/tabs";
import { ancestorKeys } from "../ancestors";
import type { TemplateSamples } from "../forms/autocomplete";
import { ConfigForm } from "../forms/ConfigForm";
import type { JsonSchema } from "../forms/schema";
import {
  hasErrorEdge,
  NODE_ERROR_PORT,
  nextNodeKey,
  withEdge,
  withNode,
  withNodeConfig,
  withoutNode,
} from "../graph";
import { categoryStyleFor, visualFor } from "../nodeVisuals";
import { RenameError, renameNodeKey } from "../rename";
import { useLastRunSteps } from "../runview/lastRun";
import { useDraft, useEditor, useEditorState } from "../store/EditorProvider";
import { DataPane } from "./DataPane";
import { NodeSettingsTab } from "./NodeSettingsTab";
import { type NodeSettingsPatch, withNodeSettings } from "./nodeSettings";

/**
 * An Email Node's output says `delivery: "logged"` when the service only wrote the message to its
 * log (no mail server configured). The Step still succeeded, so the panel marks it. Returns the
 * output's note when the send was logged only, and null otherwise.
 */
function loggedEmailNote(type: string, output: unknown): string | null {
  if (type !== "email" || typeof output !== "object" || output === null) {
    return null;
  }
  const { delivery, note } = output as { delivery?: unknown; note?: unknown };
  if (delivery !== "logged") return null;
  return typeof note === "string" ? note : "";
}

/** The server's problems with a Node's config, by top-level field name (`/nodes/2/config/url`). */
function configProblems(
  issues: readonly ValidationIssue[],
  nodeKey: string,
): Record<string, string> {
  const byField: Record<string, string> = {};
  for (const issue of issues) {
    if (issue.node_key !== nodeKey) continue;
    const field = /\/config\/([^/]+)/.exec(issue.path)?.[1];
    if (field !== undefined && byField[field] === undefined) {
      byField[field] = issue.message;
    }
  }
  return byField;
}

/**
 * The contents of the node panel: the Node's name, a Parameters tab (the generated form) and a
 * Settings tab, between the Input and Output panes of the last Run. Every edit goes through the
 * draft store.
 */
export function NodePanel({
  node,
  onClose,
}: {
  node: DraftNode;
  onClose: () => void;
}) {
  const { store, lookup, nodeTypes, expressionFields } = useEditor();
  const draft = useDraft();
  const issues = useEditorState((state) => state.issues);
  const lastRun = useLastRunSteps();
  const info = lookup(node.type, node.type_version);
  const visual = visualFor(node.type);
  const Icon = visual.icon;
  const tint = categoryStyleFor(node.type).color;

  const ancestors = useMemo(
    () => ancestorKeys(draft, node.key),
    [draft, node.key],
  );
  const parents = useMemo(
    () => [
      ...new Set(
        draft.edges
          .filter((edge) => edge.to === node.key)
          .map((edge) => edge.from),
      ),
    ],
    [draft.edges, node.key],
  );
  const problems = useMemo(
    () => configProblems(issues, node.key),
    [issues, node.key],
  );
  const samples = useMemo<TemplateSamples>(() => {
    const steps: Record<string, unknown> = {};
    for (const [key, step] of Object.entries(lastRun)) {
      if (step.output !== undefined && step.output !== null)
        steps[key] = step.output;
    }
    return { steps };
  }, [lastRun]);

  const [renameError, setRenameError] = useState<string | null>(null);
  const [name, setName] = useState(node.key);
  const [source, setSource] = useState("self");

  function rename() {
    const next = name.trim();
    if (next === node.key) {
      setRenameError(null);
      return;
    }
    try {
      store.commit(
        renameNodeKey(store.getState().draft, node.key, next, expressionFields),
        {
          selection: { nodeKeys: [next] },
          // Keep the panel on this Node under its new key.
          openNode: next,
        },
      );
      setRenameError(null);
    } catch (error) {
      if (!(error instanceof RenameError)) throw error;
      setRenameError(error.message);
    }
  }

  function onNameKey(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Enter") rename();
    if (event.key === "Escape") {
      setName(node.key);
      setRenameError(null);
    }
  }

  /** Adds a Node of the first catalog type and draws the Edge from this Node's error port to it. */
  function addErrorPath() {
    const first = nodeTypes[0];
    if (!first) return;
    const current = store.getState().draft;
    const newKey = nextNodeKey(
      first.type,
      current.nodes.map((candidate) => candidate.key),
    );
    const added = withNode(current, {
      key: newKey,
      type: first.type,
      type_version: first.type_version,
      config: {},
      ui: { x: (node.ui?.x ?? 0) + 240, y: (node.ui?.y ?? 0) + 140 },
    });
    store.commit(
      withEdge(
        added,
        { from: node.key, port: NODE_ERROR_PORT, to: newKey },
        crypto.randomUUID(),
      ),
      { selection: { nodeKeys: [newKey] } },
    );
  }

  const self = lastRun[node.key];
  const loggedNote = loggedEmailNote(node.type, self?.output);
  const parentStep = source === "self" ? undefined : lastRun[source];
  const inputValue = source === "self" ? self?.input : parentStep?.output;
  const hasInput =
    source === "self" ? self !== undefined : parentStep !== undefined;
  const failed = self?.error !== undefined && self.error !== null;

  return (
    <>
      <header className="flex items-center gap-3 border-b border-border px-5 py-3 pr-14">
        <span
          className="flex size-9 shrink-0 items-center justify-center rounded-lg"
          style={{
            color: tint,
            backgroundColor: `color-mix(in oklab, ${tint} 16%, transparent)`,
          }}
        >
          <Icon className="size-[18px]" aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <input
            aria-label="Node name"
            value={name}
            maxLength={40}
            spellCheck={false}
            aria-invalid={renameError ? true : undefined}
            className="w-full max-w-xs rounded-md border border-transparent bg-transparent px-1.5 py-0.5 -ml-1.5 text-base font-semibold tracking-tight transition-colors hover:border-input focus-visible:border-ring focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/40"
            onChange={(event) => setName(event.target.value)}
            onKeyDown={onNameKey}
            onBlur={rename}
          />
          <p className="text-xs text-muted-foreground">
            {visual.label} · {node.type} v{node.type_version}
            {info === undefined &&
              " (this type is not available on the server)"}
          </p>
        </div>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => {
            store.commit(withoutNode(store.getState().draft, node.key));
            onClose();
          }}
        >
          <Trash2 /> Delete
        </Button>
      </header>
      {renameError && (
        <p
          role="alert"
          className="flex items-center gap-2 border-b border-danger/30 bg-danger/10 px-5 py-1.5 text-xs text-danger"
        >
          <AlertTriangle className="size-3.5" />
          {renameError}
        </p>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)_minmax(0,1fr)] divide-x divide-border">
        <DataPane
          title="Input"
          hint={
            source === "self"
              ? "This node's settings as the last Run used them"
              : `Output of ${source}`
          }
          hasData={hasInput}
          value={inputValue}
          emptyTitle="No input data yet"
          emptyText="Test the workflow to see the data this node received."
          chooser={
            parents.length > 0 ? (
              <NativeSelect
                aria-label="Input source"
                className="h-7 text-xs"
                value={source}
                onChange={(event) => setSource(event.target.value)}
              >
                <option value="self">Resolved settings</option>
                {parents.map((key) => (
                  <option key={key} value={key}>
                    Output of {key}
                  </option>
                ))}
              </NativeSelect>
            ) : undefined
          }
        />

        <Tabs defaultValue="parameters" className="min-h-0 min-w-0 gap-0">
          <TabsList className="px-4">
            <TabsTrigger value="parameters">Parameters</TabsTrigger>
            <TabsTrigger value="settings">Settings</TabsTrigger>
          </TabsList>
          <TabsContent
            value="parameters"
            className="min-h-0 flex-1 overflow-y-auto p-5"
          >
            {info === undefined ? (
              <p className="text-sm text-muted-foreground">
                This node's type is not available on the server, so it cannot be
                configured here.
              </p>
            ) : (
              <ConfigForm
                key={`config-${node.key}`}
                schema={info.config_schema as JsonSchema}
                config={node.config}
                ancestors={ancestors}
                samples={samples}
                issues={problems}
                onChange={(config) =>
                  store.commit(
                    withNodeConfig(store.getState().draft, node.key, config),
                    {
                      coalesceKey: `config:${node.key}`,
                    },
                  )
                }
              />
            )}
          </TabsContent>
          <TabsContent
            value="settings"
            className="min-h-0 flex-1 overflow-y-auto p-5"
          >
            <NodeSettingsTab
              node={node}
              hasErrorPath={hasErrorEdge(draft, node.key)}
              canAddErrorPath={nodeTypes.length > 0}
              onAddErrorPath={addErrorPath}
              onChange={(patch: NodeSettingsPatch) =>
                store.commit(
                  withNodeSettings(store.getState().draft, node.key, patch),
                  {
                    coalesceKey: `settings:${node.key}`,
                  },
                )
              }
            />
          </TabsContent>
        </Tabs>

        <DataPane
          title="Output"
          hint={self ? `Last Run: ${self.status}` : undefined}
          hasData={self !== undefined && (failed || self.output !== undefined)}
          value={self?.output}
          error={failed ? self?.error : undefined}
          emptyTitle="No output data yet"
          emptyText="Test the workflow to see what this node produced."
          badge={
            loggedNote !== null ? (
              <Badge variant="warning" title={loggedNote}>
                <AlertTriangle />
                Logged only, not sent
              </Badge>
            ) : undefined
          }
        />
      </div>
    </>
  );
}
