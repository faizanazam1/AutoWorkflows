/**
 * The panel slot. PLACEHOLDER for ticket 05, which replaces this file's body and may add files in
 * this directory. The skeleton renders it as the right-hand child of the editor body, so the panel
 * decides its own presentation: this stand-in is a fixed-width inspector column for the selected
 * Node; ticket 05's slide-over renders through a portal and takes no space.
 *
 * "Node opened" is `openedNodeKey` in the store (set by double-click on the canvas). The stand-in
 * follows the selection instead, so a single click still shows something while the canvas is a
 * placeholder.
 */

import { Trash2, Waypoints } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Button } from "../../components/ui/button";
import { Input, Label } from "../../components/ui/input";
import { ancestorKeys } from "../ancestors";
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
import { visualFor } from "../nodeVisuals";
import { RenameError, renameNodeKey } from "../rename";
import { useDraft, useEditor, useEditorState } from "../store/EditorProvider";

export function PanelSlot() {
  const { store, lookup, nodeTypes, expressionFields } = useEditor();
  const draft = useDraft();
  const selectedKey = useEditorState(
    (state) => state.selection.nodeKeys.at(-1) ?? null,
  );
  const node = draft.nodes.find((candidate) => candidate.key === selectedKey);

  if (!node) {
    return (
      <aside
        aria-label="Selected node"
        data-slot="panel"
        className="hidden w-72 shrink-0 border-l border-border bg-card p-4 text-sm text-muted-foreground lg:block"
      >
        Select a node to see its key and ports.
      </aside>
    );
  }

  const info = lookup(node.type, node.type_version);
  const known = info !== undefined;
  const ports = info?.ports ?? [];
  const visual = visualFor(node.type);
  const Icon = visual.icon;

  /** Adds a Node of the first catalog type and draws the Edge from this Node's error port to it. */
  function continueOnError() {
    const first = nodeTypes[0];
    if (!first || !node) return;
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

  return (
    <aside
      aria-label="Selected node"
      data-slot="panel"
      className="flex w-80 shrink-0 flex-col gap-4 overflow-y-auto border-l border-border bg-card p-4"
    >
      <div className="flex items-center gap-2.5">
        <span className="flex size-8 items-center justify-center rounded-lg bg-muted">
          <Icon className="size-4" aria-hidden />
        </span>
        <div className="min-w-0">
          <p className="truncate text-sm font-medium">{node.key}</p>
          <p className="text-xs text-muted-foreground">
            {node.type} v{node.type_version}
            {known ? "" : " (this type is not available on the server)"}
          </p>
        </div>
      </div>

      <RenameForm
        key={`rename-${node.key}`}
        nodeKey={node.key}
        onRename={(newKey) => {
          try {
            store.commit(
              renameNodeKey(
                store.getState().draft,
                node.key,
                newKey,
                expressionFields,
              ),
              {
                selection: { nodeKeys: [newKey] },
                openNode:
                  store.getState().openedNodeKey === node.key
                    ? newKey
                    : undefined,
              },
            );
            return null;
          } catch (error) {
            if (error instanceof RenameError) return error.message;
            throw error;
          }
        }}
      />

      <p className="text-xs text-muted-foreground">
        Ports: {ports.length > 0 ? ports.join(", ") : "none"}
      </p>

      {known && info.config_schema !== undefined && (
        <ConfigForm
          key={`config-${node.key}`}
          schema={info.config_schema as JsonSchema}
          config={node.config}
          ancestors={ancestorKeys(draft, node.key)}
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

      <div className="mt-auto flex flex-wrap gap-2 border-t border-border pt-4">
        <Button
          variant="outline"
          size="sm"
          onClick={continueOnError}
          disabled={nodeTypes.length === 0 || hasErrorEdge(draft, node.key)}
        >
          <Waypoints /> Continue on error
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() =>
            store.commit(withoutNode(store.getState().draft, node.key))
          }
        >
          <Trash2 /> Delete node
        </Button>
      </div>
    </aside>
  );
}

function RenameForm({
  nodeKey,
  onRename,
}: {
  nodeKey: string;
  /** Returns a message when the rename was refused, or null when it went through. */
  onRename: (newKey: string) => string | null;
}) {
  const [value, setValue] = useState(nodeKey);
  const [error, setError] = useState<string | null>(null);

  function submit(event: FormEvent) {
    event.preventDefault();
    setError(onRename(value.trim()));
  }

  return (
    <form className="flex flex-col gap-1.5" onSubmit={submit}>
      <Label htmlFor="node-key">Node key</Label>
      <div className="flex gap-2">
        <Input
          id="node-key"
          value={value}
          maxLength={40}
          onChange={(event) => setValue(event.target.value)}
        />
        <Button
          type="submit"
          variant="secondary"
          disabled={value.trim() === nodeKey}
        >
          Rename key
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-xs text-danger">
          {error}
        </p>
      )}
    </form>
  );
}
