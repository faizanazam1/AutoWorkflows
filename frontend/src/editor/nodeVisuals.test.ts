import { describe, expect, it } from "vitest";
import {
  NODE_STATUS_META,
  NODE_STATUSES,
  nodeStatusFromStep,
} from "./nodeStatus";
import {
  CATEGORY_STYLES,
  categoryStyleFor,
  FALLBACK_VISUAL,
  NODE_VISUALS,
  triggerVisualFor,
  visualFor,
} from "./nodeVisuals";

describe("node visuals", () => {
  it("covers every built-in Node type, in the picker's categories", () => {
    const categories = (types: string[]) =>
      types.map((t) => visualFor(t).category);
    expect(categories(["condition", "loop", "subworkflow"])).toEqual([
      "flow",
      "flow",
      "flow",
    ]);
    expect(categories(["transform"])).toEqual(["data"]);
    expect(categories(["http"])).toEqual(["network"]);
    expect(categories(["email", "discord", "slack"])).toEqual([
      "communication",
      "communication",
      "communication",
    ]);
    expect(categories(["delay", "wait", "approval"])).toEqual([
      "wait",
      "wait",
      "wait",
    ]);
  });

  it("gives an unknown Node type the generic look, labelled with its type", () => {
    const visual = visualFor("acme.crm_lookup");

    expect(visual.icon).toBe(FALLBACK_VISUAL.icon);
    expect(visual.category).toBe("other");
    expect(visual.label).toBe("acme.crm_lookup");
    expect(categoryStyleFor("acme.crm_lookup")).toBe(CATEGORY_STYLES.other);
  });

  it("gives every category a colour and a distinct picker order", () => {
    const orders = Object.values(CATEGORY_STYLES).map((c) => c.order);
    expect(new Set(orders).size).toBe(orders.length);
    for (const visual of Object.values(NODE_VISUALS)) {
      expect(CATEGORY_STYLES[visual.category].color).toMatch(/^#/);
    }
  });

  it("has an icon for each Trigger kind and a fallback for a new one", () => {
    for (const kind of ["webhook", "schedule", "polling", "manual"]) {
      expect(triggerVisualFor(kind).label.toLowerCase()).toBe(kind);
    }
    expect(triggerVisualFor("telepathy").label).toBe("telepathy");
  });
});

describe("node status", () => {
  it("describes all six statuses with a label and an icon, not only a colour", () => {
    expect(NODE_STATUSES).toEqual([
      "idle",
      "running",
      "succeeded",
      "failed",
      "skipped",
      "waiting",
    ]);
    const labels = NODE_STATUSES.map((s) => NODE_STATUS_META[s].label);
    expect(new Set(labels).size).toBe(6);
    expect(NODE_STATUS_META.running.spin).toBe(true);
  });

  it("maps a Step's server status to a tile status", () => {
    expect(nodeStatusFromStep("queued")).toBe("idle");
    expect(nodeStatusFromStep("pending")).toBe("idle");
    expect(nodeStatusFromStep("running")).toBe("running");
    expect(nodeStatusFromStep("waiting")).toBe("waiting");
    expect(nodeStatusFromStep("succeeded")).toBe("succeeded");
    expect(nodeStatusFromStep("failed")).toBe("failed");
    expect(nodeStatusFromStep("skipped")).toBe("skipped");
    expect(nodeStatusFromStep("upstream_failed")).toBe("skipped");
    expect(nodeStatusFromStep("cancelled")).toBe("skipped");
    expect(nodeStatusFromStep("mystery")).toBe("idle");
  });
});
