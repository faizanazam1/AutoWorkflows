import { describe, expect, it } from "vitest";
import { relativeTime, successRateText } from "./format";
import { copyName, exportFileName, NAME_MAX, pickFreeName } from "./names";
import { nextSort, sortRows } from "./sort";

describe("pickFreeName", () => {
  it("uses the base name when it is free, else the first free number", () => {
    expect(pickFreeName("My workflow", [])).toBe("My workflow");
    expect(pickFreeName("My workflow", ["Nightly"])).toBe("My workflow");
    expect(pickFreeName("My workflow", ["My workflow"])).toBe("My workflow 2");
    expect(
      pickFreeName("My workflow", [
        "My workflow",
        "My workflow 2",
        "My workflow 4",
      ]),
    ).toBe("My workflow 3");
  });
});

describe("copyName", () => {
  it("adds ' copy' and shortens a name that would pass the limit", () => {
    expect(copyName("Nightly sync")).toBe("Nightly sync copy");
    const long = "x".repeat(NAME_MAX);
    expect(copyName(long).length).toBe(NAME_MAX);
    expect(copyName(long).endsWith(" copy")).toBe(true);
  });
});

describe("exportFileName", () => {
  it("names the file after the Workflow and drops characters a file name cannot hold", () => {
    expect(exportFileName("Nightly sync")).toBe("Nightly sync.json");
    expect(exportFileName("a/b:c*d")).toBe("a b c d.json");
    expect(exportFileName("   ")).toBe("workflow.json");
  });
});

describe("sortRows", () => {
  const rows = [
    { id: "1", name: "beta", success_rate_7d: 0.5, last_run: null },
    {
      id: "2",
      name: "alpha",
      success_rate_7d: null,
      last_run: { at: "2026-12-16T10:00:00Z" },
    },
    {
      id: "3",
      name: "gamma",
      success_rate_7d: 1,
      last_run: { at: "2026-12-15T10:00:00Z" },
    },
  ] as never[];

  it("keeps the server order when no column is chosen", () => {
    expect(
      sortRows(rows, null).map((row) => (row as { id: string }).id),
    ).toEqual(["1", "2", "3"]);
  });

  it("sorts by name, and puts rows without a value last", () => {
    const names = (sort: Parameters<typeof sortRows>[1]) =>
      sortRows(rows, sort).map((row) => (row as { name: string }).name);
    expect(names({ key: "name", direction: "ascending" })).toEqual([
      "alpha",
      "beta",
      "gamma",
    ]);
    expect(names({ key: "success", direction: "descending" })).toEqual([
      "gamma",
      "beta",
      "alpha",
    ]);
    expect(names({ key: "last_run", direction: "descending" })).toEqual([
      "alpha",
      "gamma",
      "beta",
    ]);
  });

  it("cycles a column through ascending, descending and back to the server order", () => {
    const first = nextSort(null, "name");
    const second = nextSort(first, "name");
    expect(first).toEqual({ key: "name", direction: "ascending" });
    expect(second).toEqual({ key: "name", direction: "descending" });
    expect(nextSort(second, "name")).toBeNull();
  });
});

describe("formatting", () => {
  it("reads times relative to now, and future times as just now", () => {
    const now = Date.parse("2026-12-16T12:00:00Z");
    expect(relativeTime("2026-12-16T11:57:00Z", now)).toBe("3 min ago");
    expect(relativeTime("2026-12-16T10:00:00Z", now)).toBe("2 h ago");
    expect(relativeTime("2026-12-14T12:00:00Z", now)).toBe("2 d ago");
    expect(relativeTime("2026-12-16T12:05:00Z", now)).toBe("just now");
  });

  it("shows the 7-day success rate as a percentage or a dash", () => {
    expect(successRateText(0.666)).toBe("67%");
    expect(successRateText(null)).toBe("—");
  });
});
