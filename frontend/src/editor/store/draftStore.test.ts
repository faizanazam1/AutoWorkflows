import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api/client";
import type { Draft } from "../../api/types";
import { withNode, withoutNode } from "../graph";
import type { RunOverlay } from "../seams";
import { COALESCE_MS, DraftStore } from "./draftStore";

const BASE: Draft = {
  schema_version: 1,
  nodes: [
    {
      key: "a",
      type: "transform",
      type_version: 1,
      config: {},
      ui: { x: 0, y: 0 },
    },
    {
      key: "b",
      type: "transform",
      type_version: 1,
      config: {},
      ui: { x: 200, y: 0 },
    },
  ],
  edges: [{ id: "e1", from: "a", port: "main", to: "b" }],
};

const OVERLAY: RunOverlay = {
  runId: "r1",
  nodes: { a: { status: "succeeded" } },
  edges: { e1: "fired" },
};

function node(key: string) {
  return {
    key,
    type: "transform",
    type_version: 1,
    config: {},
    ui: { x: 0, y: 0 },
  };
}

function makeStore(save = vi.fn(async (_draft: Draft) => [] as never[])) {
  const store = new DraftStore({ draft: BASE, save, autosaveDelayMs: 100 });
  return { store, save };
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  localStorage.clear();
});

describe("autosave", () => {
  it("saves a changed Draft after the quiet period, once", async () => {
    const { store, save } = makeStore();

    store.commit(withNode(BASE, node("c")));
    store.commit(withNode(store.getState().draft, node("d")));
    expect(store.getState().saveState.status).toBe("pending");
    await vi.advanceTimersByTimeAsync(100);

    expect(save).toHaveBeenCalledTimes(1);
    expect(save.mock.calls[0]?.[0].nodes.map((n) => n.key)).toEqual([
      "a",
      "b",
      "c",
      "d",
    ]);
    expect(store.getState().saveState.status).toBe("saved");
  });

  it("does not save, or add history, when the graph did not change", async () => {
    const { store, save } = makeStore();

    store.commit({ ...BASE, nodes: [...BASE.nodes] });
    await vi.advanceTimersByTimeAsync(500);

    expect(save).not.toHaveBeenCalled();
    expect(store.getState().canUndo).toBe(false);
  });

  it("flush saves at once and keeps the problems the server reports", async () => {
    const issue = {
      path: "/nodes/0",
      code: "x",
      message: "bad",
      node_key: "a",
    };
    const { store, save } = makeStore(vi.fn(async () => [issue] as never[]));

    store.commit(withNode(BASE, node("c")));
    await store.flush();

    expect(save).toHaveBeenCalledTimes(1);
    expect(store.getState().issues).toEqual([issue]);
  });

  it("keeps the old problems after a network failure, and replaces them when the refusal names some", async () => {
    const old = { path: "/a", code: "old", message: "old problem" };
    const fresh = { path: "/b", code: "new", message: "new problem" };
    let failure: ApiError = new ApiError({
      status: 0,
      code: "network_error",
      title: "offline",
    });
    const store = new DraftStore({
      draft: BASE,
      issues: [old],
      autosaveDelayMs: 100,
      save: async () => {
        throw failure;
      },
    });

    store.commit(withNode(BASE, node("c")));
    await expect(store.flush()).rejects.toBe(failure);
    expect(store.getState().issues).toEqual([old]);
    expect(store.getState().saveState.status).toBe("error");

    failure = new ApiError({
      status: 422,
      code: "graph_invalid",
      title: "invalid",
      errors: [fresh],
    });
    await expect(store.flush()).rejects.toBe(failure);
    expect(store.getState().issues).toEqual([fresh]);
  });
});

describe("undo and redo", () => {
  it("undoes and redoes a change, and a new change drops the redo steps", async () => {
    const { store, save } = makeStore();
    store.commit(withNode(BASE, node("c")));
    expect(store.getState().canUndo).toBe(true);
    expect(store.getState().canRedo).toBe(false);

    store.undo();
    expect(store.getState().draft).toBe(BASE);
    expect(store.getState().canUndo).toBe(false);
    expect(store.getState().canRedo).toBe(true);

    store.redo();
    expect(store.getState().draft.nodes.map((n) => n.key)).toEqual([
      "a",
      "b",
      "c",
    ]);

    store.undo();
    store.commit(withNode(BASE, node("z")));
    expect(store.getState().canRedo).toBe(false);

    // Undo and redo are edits too: the restored Draft is autosaved.
    await vi.advanceTimersByTimeAsync(100);
    expect(save.mock.calls.at(-1)?.[0].nodes.map((n) => n.key)).toEqual([
      "a",
      "b",
      "z",
    ]);
  });

  it("undoes a delete together with its Edges", () => {
    const { store } = makeStore();
    store.commit(withoutNode(BASE, "a"));
    expect(store.getState().draft.edges).toEqual([]);

    store.undo();

    expect(store.getState().draft.edges).toHaveLength(1);
  });

  it("records a group as one step", () => {
    const { store } = makeStore();

    store.beginGroup();
    for (const x of [10, 20, 30]) {
      store.commit({
        ...BASE,
        nodes: BASE.nodes.map((n) =>
          n.key === "a" ? { ...n, ui: { x, y: 0 } } : n,
        ),
      });
    }
    store.endGroup();
    expect(store.getState().draft.nodes[0]?.ui?.x).toBe(30);

    store.undo();

    expect(store.getState().draft.nodes[0]?.ui?.x).toBe(0);
    expect(store.getState().canUndo).toBe(false);
  });

  it("records no step for a group that changed nothing", () => {
    const { store } = makeStore();
    store.beginGroup();
    store.endGroup();
    expect(store.getState().canUndo).toBe(false);
  });

  it("merges commits with the same coalesce key made close together, and splits them after a pause", () => {
    const { store } = makeStore();
    const typed = (text: string) => ({
      ...BASE,
      nodes: BASE.nodes.map((n) =>
        n.key === "a" ? { ...n, config: { text } } : n,
      ),
    });

    store.commit(typed("h"), { coalesceKey: "config:a" });
    store.commit(typed("hi"), { coalesceKey: "config:a" });
    vi.advanceTimersByTime(COALESCE_MS + 1);
    store.commit(typed("hi there"), { coalesceKey: "config:a" });

    store.undo();
    expect(store.getState().draft.nodes[0]?.config).toEqual({ text: "hi" });
    store.undo();
    expect(store.getState().draft).toBe(BASE);
  });

  it("keeps at most the history limit", () => {
    const store = new DraftStore({
      draft: BASE,
      save: async () => [],
      historyLimit: 2,
    });
    for (const key of ["c", "d", "e"]) {
      store.commit(withNode(store.getState().draft, node(key)));
    }
    store.undo();
    store.undo();
    store.undo();
    expect(store.getState().draft.nodes.map((n) => n.key)).toEqual([
      "a",
      "b",
      "c",
    ]);
  });
});

describe("selection and the opened Node", () => {
  it("drops keys that no longer exist when the Draft changes", () => {
    const { store } = makeStore();
    store.select({ nodeKeys: ["a", "b"], edgeIds: ["e1"] });
    store.openNode("a");

    store.commit(withoutNode(BASE, "a"));

    expect(store.getState().selection).toEqual({
      nodeKeys: ["b"],
      edgeIds: [],
    });
    expect(store.getState().openedNodeKey).toBeNull();
  });

  it("can select the Node it just added in the same step", () => {
    const { store } = makeStore();

    store.commit(withNode(BASE, node("c")), { selection: { nodeKeys: ["c"] } });

    expect(store.getState().selection.nodeKeys).toEqual(["c"]);
  });

  it("does not notify when the selection is set to what it already is", () => {
    const { store } = makeStore();
    store.selectNode("a");
    const listener = vi.fn();
    store.subscribe(listener);

    store.selectNode("a");
    store.openNode(null);

    expect(listener).not.toHaveBeenCalled();
  });
});

describe("the Run overlay", () => {
  it("is cleared by an edit, with a flag the editor can show, but not by a move", () => {
    const { store } = makeStore();
    store.setOverlay(OVERLAY);

    store.commit(
      {
        ...BASE,
        nodes: BASE.nodes.map((n) =>
          n.key === "a" ? { ...n, ui: { x: 5, y: 5 } } : n,
        ),
      },
      { keepOverlay: true },
    );
    expect(store.getState().overlay).toBe(OVERLAY);

    store.commit(withNode(store.getState().draft, node("c")));
    expect(store.getState().overlay).toBeNull();
    expect(store.getState().overlayClearedByEdit).toBe(true);

    store.setOverlay(OVERLAY);
    expect(store.getState().overlayClearedByEdit).toBe(false);
  });

  it("is never part of the Draft that is saved", async () => {
    const { store, save } = makeStore();
    store.setOverlay(OVERLAY);
    store.commit(withNode(BASE, node("c")));
    await vi.advanceTimersByTimeAsync(100);

    expect(JSON.stringify(save.mock.calls[0]?.[0])).not.toContain("fired");
  });
});

describe("view state", () => {
  it("is kept in the browser per Workflow, apart from the Draft and the history", () => {
    const options = {
      draft: BASE,
      save: async () => [],
      viewStorageKey: "aw-editor-view:w1",
    };
    const store = new DraftStore(options);

    store.updateView({ triggerPositions: { t1: { x: 1, y: 2 } } });

    expect(store.getState().canUndo).toBe(false);
    expect(new DraftStore(options).getState().view.triggerPositions).toEqual({
      t1: { x: 1, y: 2 },
    });
  });
});
