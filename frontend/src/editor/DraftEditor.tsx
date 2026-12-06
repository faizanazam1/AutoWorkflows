import {
  Background,
  type Connection,
  Controls,
  type EdgeChange,
  type NodeChange,
  ReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { type FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { toApiError, type ValidationIssue } from "../api/client";
import { usePublishMutation, useSaveDraftMutation } from "../api/queries";
import type { Draft, NodeTypeInfo, Workflow } from "../api/types";
import { ancestorKeys } from "./ancestors";
import { BodyUpdatesBanner } from "./BodyUpdatesBanner";
import { DraftSaver, type SaveState } from "./draftSaver";
import { ConfigForm } from "./forms/ConfigForm";
import type { JsonSchema } from "./forms/schema";
import {
  type DraftFlowNode,
  defaultPosition,
  hasErrorEdge,
  highlightsFor,
  NODE_ERROR_PORT,
  type NodeTypeLookup,
  nextNodeKey,
  toFlowEdges,
  toFlowNodes,
  withEdge,
  withNode,
  withNodeConfig,
  withNodePosition,
  withoutEdge,
  withoutNode,
} from "./graph";
import { NodeCard } from "./NodeCard";
import {
  type ExpressionFieldLookup,
  RenameError,
  renameNodeKey,
} from "./rename";
import { TestRunPanel } from "./TestRunPanel";

const NODE_TYPES = { draftNode: NodeCard };

interface Notice {
  tone: "status" | "alert";
  text: string;
}

function typeChoice(info: NodeTypeInfo): string {
  return `${info.type}@${info.type_version}`;
}

function statusText(state: SaveState, problems: number): string {
  switch (state.status) {
    case "idle":
      return "";
    case "pending":
      return "Unsaved changes";
    case "saving":
      return "Saving…";
    case "saved":
      if (problems === 0) return "All changes saved";
      return `Saved, ${problems} ${problems === 1 ? "problem" : "problems"}`;
    case "error":
      return `Not saved: ${toApiError(state.error).title}`;
  }
}

interface EditorProps {
  workflow: Workflow;
  nodeTypes: NodeTypeInfo[];
}

/**
 * The visual editor for one Workflow's Draft.
 *
 * The Draft is the source of truth. Every edit goes through `commit`, which updates the
 * on-screen copy and schedules an autosave when the graph JSON really changed. Selecting a Node
 * does not count as a change. Publish saves what is pending first, because the server publishes
 * the stored Draft, not the one on screen.
 */
export function DraftEditor({ workflow, nodeTypes }: EditorProps) {
  const id = workflow.id;
  // Read once from the workflow. Later refreshes of the query do not replace the editor's copy.
  const [draft, setDraft] = useState<Draft>(workflow.draft);
  const draftRef = useRef<Draft>(workflow.draft);
  const scheduledJson = useRef(JSON.stringify(workflow.draft));
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  // The problems the server stored with the Draft. Each save replaces them with its response's.
  const [issues, setIssues] = useState<ValidationIssue[]>(
    workflow.draft_issues ?? [],
  );
  const [saveState, setSaveState] = useState<SaveState>({ status: "idle" });
  const [notice, setNotice] = useState<Notice | null>(null);
  const [chosenType, setChosenType] = useState(() =>
    nodeTypes[0] ? typeChoice(nodeTypes[0]) : "",
  );

  const saveDraft = useSaveDraftMutation(id);
  const publish = usePublishMutation(id);

  const lookup = useMemo<NodeTypeLookup>(() => {
    const byKey = new Map(nodeTypes.map((info) => [typeChoice(info), info]));
    return (type, typeVersion) => byKey.get(`${type}@${typeVersion}`);
  }, [nodeTypes]);

  const expressionFields = useMemo<ExpressionFieldLookup>(
    () => (type, typeVersion) =>
      lookup(type, typeVersion)?.expression_fields ?? [],
    [lookup],
  );

  // One saver per editor. Its `save` keeps the server's problems so the editor can show them.
  const [saver] = useState(
    () =>
      new DraftSaver<Draft>({
        save: async (value) => {
          try {
            const saved = await saveDraft.mutateAsync(value);
            setIssues(saved.draft_issues ?? []);
          } catch (error) {
            // Only a refusal that names problems replaces them. A network failure keeps them.
            const failure = toApiError(error);
            if (failure.errors.length > 0) setIssues(failure.errors);
            throw error;
          }
        },
        onState: setSaveState,
      }),
  );

  // Leaving the editor saves what is still pending, so a quick edit before navigating is kept.
  useEffect(
    () => () => {
      void saver.flush().catch(() => undefined);
    },
    [saver],
  );

  const highlights = useMemo(() => highlightsFor(issues), [issues]);

  function commit(next: Draft) {
    draftRef.current = next;
    setDraft(next);
    const json = JSON.stringify(next);
    if (json !== scheduledJson.current) {
      scheduledJson.current = json;
      saver.schedule(next);
    }
  }

  function onNodesChange(changes: NodeChange<DraftFlowNode>[]) {
    for (const change of changes) {
      if (change.type === "position" && change.position) {
        commit(withNodePosition(draftRef.current, change.id, change.position));
      } else if (change.type === "remove") {
        commit(withoutNode(draftRef.current, change.id));
        setSelectedKey((current) => (current === change.id ? null : current));
      } else if (change.type === "select") {
        setSelectedKey((current) => {
          if (change.selected) return change.id;
          return current === change.id ? null : current;
        });
      }
    }
  }

  function onEdgesChange(changes: EdgeChange[]) {
    for (const change of changes) {
      if (change.type === "remove") {
        commit(withoutEdge(draftRef.current, change.id));
      }
    }
  }

  function onConnect(connection: Connection) {
    if (!connection.source || !connection.target || !connection.sourceHandle)
      return;
    commit(
      withEdge(
        draftRef.current,
        {
          from: connection.source,
          port: connection.sourceHandle,
          to: connection.target,
        },
        crypto.randomUUID(),
      ),
    );
  }

  /** Adds a Node of the chosen type, unconnected, and returns its key. */
  function addNode(): string | null {
    const info = nodeTypes.find(
      (candidate) => typeChoice(candidate) === chosenType,
    );
    if (!info) return null;
    const current = draftRef.current;
    const key = nextNodeKey(
      info.type,
      current.nodes.map((node) => node.key),
    );
    const position = defaultPosition(current.nodes.length);
    commit(
      withNode(current, {
        key,
        type: info.type,
        type_version: info.type_version,
        config: {},
        ui: { x: position.x, y: position.y },
      }),
    );
    return key;
  }

  /**
   * "Continue on error" (spec story 33): adds a Node of the chosen type and draws the Edge from
   * the source's error port to it, so a failure carries on instead of failing the Run.
   */
  function continueOnError(sourceKey: string) {
    const newKey = addNode();
    if (newKey === null) return;
    commit(
      withEdge(
        draftRef.current,
        { from: sourceKey, port: NODE_ERROR_PORT, to: newKey },
        crypto.randomUUID(),
      ),
    );
    setSelectedKey(newKey);
  }

  async function publishDraft() {
    setNotice(null);
    try {
      await saver.flush();
      const version = await publish.mutateAsync();
      setIssues([]);
      setNotice({
        tone: "status",
        text: `Published version ${version.version_no}.`,
      });
    } catch (error) {
      const failure = toApiError(error);
      setIssues(failure.errors);
      setNotice({ tone: "alert", text: failure.title });
    }
  }

  const flowNodes = toFlowNodes(draft, lookup, highlights, selectedKey);
  const flowEdges = toFlowEdges(draft, highlights);
  const selectedNode =
    draft.nodes.find((node) => node.key === selectedKey) ?? null;
  const selectedInfo = selectedNode
    ? lookup(selectedNode.type, selectedNode.type_version)
    : undefined;

  return (
    <section className="editor">
      <div className="editor-toolbar">
        <Link to="/workflows">Workflows</Link>
        <Link to={`/workflows/${id}/versions`}>Versions</Link>
        <h1>{workflow.name}</h1>
        <span role="status" className="editor-save">
          {statusText(saveState, issues.length)}
        </span>
        <label>
          Node type
          <select
            value={chosenType}
            onChange={(event) => setChosenType(event.target.value)}
          >
            {nodeTypes.map((info) => (
              <option key={typeChoice(info)} value={typeChoice(info)}>
                {info.type} v{info.type_version}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          onClick={() => addNode()}
          disabled={nodeTypes.length === 0}
        >
          Add node
        </button>
        <button
          type="button"
          onClick={() => void publishDraft()}
          disabled={publish.isPending}
        >
          {publish.isPending ? "Publishing…" : "Publish"}
        </button>
      </div>

      {notice && (
        <p role={notice.tone} className="editor-notice">
          {notice.text}
        </p>
      )}

      <BodyUpdatesBanner workflowId={id} />

      {issues.length > 0 && (
        <ul className="editor-problems" aria-label="Problems">
          {issues.map((issue) => (
            <li key={`${issue.path}|${issue.code}|${issue.message}`}>
              {issue.node_key !== undefined && (
                <button
                  type="button"
                  className="linkish"
                  onClick={() => setSelectedKey(issue.node_key ?? null)}
                >
                  {issue.node_key}
                </button>
              )}{" "}
              {issue.message}
            </li>
          ))}
        </ul>
      )}

      <TestRunPanel
        workflowId={id}
        flush={() => saver.flush()}
        onProblems={setIssues}
      />

      <div className="editor-body">
        <div className="editor-canvas">
          <ReactFlow
            nodes={flowNodes}
            edges={flowEdges}
            nodeTypes={NODE_TYPES}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            deleteKeyCode={["Backspace", "Delete"]}
            fitView
          >
            <Background />
            <Controls />
          </ReactFlow>
        </div>

        <aside className="editor-inspector" aria-label="Selected node">
          {selectedNode ? (
            <Inspector
              key={selectedNode.key}
              nodeKey={selectedNode.key}
              type={selectedNode.type}
              typeVersion={selectedNode.type_version}
              ports={selectedInfo?.ports ?? []}
              known={selectedInfo !== undefined}
              schema={selectedInfo?.config_schema as JsonSchema | undefined}
              config={selectedNode.config}
              ancestors={ancestorKeys(draft, selectedNode.key)}
              onConfigChange={(config) =>
                commit(
                  withNodeConfig(draftRef.current, selectedNode.key, config),
                )
              }
              continueOnErrorDisabled={
                nodeTypes.length === 0 || hasErrorEdge(draft, selectedNode.key)
              }
              onContinueOnError={() => continueOnError(selectedNode.key)}
              onRename={(newKey) => {
                try {
                  commit(
                    renameNodeKey(
                      draftRef.current,
                      selectedNode.key,
                      newKey,
                      expressionFields,
                    ),
                  );
                  setSelectedKey(newKey);
                  return null;
                } catch (error) {
                  if (error instanceof RenameError) return error.message;
                  throw error;
                }
              }}
              onDelete={() => {
                commit(withoutNode(draftRef.current, selectedNode.key));
                setSelectedKey(null);
              }}
            />
          ) : (
            <p>Select a node to see its key and ports.</p>
          )}
        </aside>
      </div>
    </section>
  );
}

interface InspectorProps {
  nodeKey: string;
  type: string;
  typeVersion: number;
  ports: string[];
  known: boolean;
  /** The Node type's config JSON Schema. Undefined when the type is not on the server. */
  schema: JsonSchema | undefined;
  config: Record<string, unknown>;
  /** The Nodes upstream of this one, which its Templates may reference. */
  ancestors: string[];
  onConfigChange: (config: Record<string, unknown>) => void;
  continueOnErrorDisabled: boolean;
  onContinueOnError: () => void;
  /** Returns a message when the rename was refused, or null when it went through. */
  onRename: (newKey: string) => string | null;
  onDelete: () => void;
}

function Inspector({
  nodeKey,
  type,
  typeVersion,
  ports,
  known,
  schema,
  config,
  ancestors,
  onConfigChange,
  continueOnErrorDisabled,
  onContinueOnError,
  onRename,
  onDelete,
}: InspectorProps) {
  const [value, setValue] = useState(nodeKey);
  const [error, setError] = useState<string | null>(null);

  function submit(event: FormEvent) {
    event.preventDefault();
    setError(onRename(value.trim()));
  }

  return (
    <div>
      <form className="inspector-rename" onSubmit={submit}>
        <label>
          Node key
          <input
            value={value}
            maxLength={40}
            onChange={(event) => setValue(event.target.value)}
          />
        </label>
        <button type="submit" disabled={value.trim() === nodeKey}>
          Rename key
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      <p>
        {type} v{typeVersion}
        {known ? "" : " (this type is not available on the server)"}
      </p>
      <p>Ports: {ports.length > 0 ? ports.join(", ") : "none"}</p>
      {known && schema !== undefined && (
        <ConfigForm
          schema={schema}
          config={config}
          ancestors={ancestors}
          onChange={onConfigChange}
        />
      )}
      <button
        type="button"
        onClick={onContinueOnError}
        disabled={continueOnErrorDisabled}
      >
        Continue on error
      </button>
      <button type="button" onClick={onDelete}>
        Delete node
      </button>
    </div>
  );
}
