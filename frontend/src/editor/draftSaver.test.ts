import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DraftSaver, type SaveState } from "./draftSaver";

/** A save the test resolves or rejects by hand, so it can observe what is in flight. */
function manualSave() {
  const calls: unknown[] = [];
  const pending: Array<{
    resolve: () => void;
    reject: (error: unknown) => void;
  }> = [];
  const save = vi.fn(
    (draft: unknown) =>
      new Promise<void>((resolve, reject) => {
        calls.push(draft);
        pending.push({ resolve, reject });
      }),
  );
  return { save, calls, pending };
}

function setup<T>(save: (draft: T) => Promise<void>) {
  const states: SaveState[] = [];
  const saver = new DraftSaver<T>({
    save,
    delayMs: 800,
    onState: (state) => states.push(state),
  });
  return { saver, states };
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("DraftSaver debounce", () => {
  it("waits for the quiet period before saving", () => {
    const { save } = manualSave();
    const { saver } = setup(save);

    saver.schedule("v1");
    vi.advanceTimersByTime(799);
    expect(save).not.toHaveBeenCalled();

    vi.advanceTimersByTime(1);
    expect(save).toHaveBeenCalledTimes(1);
    expect(save).toHaveBeenCalledWith("v1");
  });

  it("restarts the quiet period on each change and saves only the latest draft", () => {
    const { save } = manualSave();
    const { saver } = setup(save);

    saver.schedule("v1");
    vi.advanceTimersByTime(500);
    saver.schedule("v2");
    vi.advanceTimersByTime(500);
    saver.schedule("v3");
    vi.advanceTimersByTime(799);
    expect(save).not.toHaveBeenCalled();

    vi.advanceTimersByTime(1);
    expect(save).toHaveBeenCalledTimes(1);
    expect(save).toHaveBeenCalledWith("v3");
  });
});

describe("DraftSaver in-flight queueing", () => {
  it("never starts a second save while one is in flight", async () => {
    const { save, pending } = manualSave();
    const { saver } = setup(save);

    saver.schedule("v1");
    vi.advanceTimersByTime(800);
    expect(save).toHaveBeenCalledTimes(1);

    saver.schedule("v2");
    vi.advanceTimersByTime(800);
    expect(save).toHaveBeenCalledTimes(1);

    pending[0]?.resolve();
    await vi.advanceTimersByTimeAsync(0);

    expect(save).toHaveBeenCalledTimes(2);
    expect(save).toHaveBeenLastCalledWith("v2");
  });

  it("coalesces several changes made during a save into one follow-up save", async () => {
    const { save, pending } = manualSave();
    const { saver } = setup(save);

    saver.schedule("v1");
    vi.advanceTimersByTime(800);
    saver.schedule("v2");
    saver.schedule("v3");
    vi.advanceTimersByTime(800);
    saver.schedule("v4");
    vi.advanceTimersByTime(800);

    pending[0]?.resolve();
    await vi.advanceTimersByTimeAsync(0);
    expect(save.mock.calls.map((c) => c[0])).toEqual(["v1", "v4"]);

    pending[1]?.resolve();
    await vi.advanceTimersByTimeAsync(2000);
    expect(save).toHaveBeenCalledTimes(2);
  });
});

describe("DraftSaver status", () => {
  it("goes pending, then saving, then saved", async () => {
    const { save, pending } = manualSave();
    const { saver, states } = setup(save);

    saver.schedule("v1");
    expect(states.at(-1)).toEqual({ status: "pending" });

    vi.advanceTimersByTime(800);
    expect(states.at(-1)).toEqual({ status: "saving" });

    pending[0]?.resolve();
    await vi.advanceTimersByTimeAsync(0);
    expect(states.at(-1)).toEqual({ status: "saved" });
  });

  it("reports the error and keeps the draft to retry on the next change", async () => {
    const { save, pending } = manualSave();
    const { saver, states } = setup(save);
    const failure = new Error("Could not save");

    saver.schedule("v1");
    vi.advanceTimersByTime(800);
    pending[0]?.reject(failure);
    await vi.advanceTimersByTimeAsync(0);

    expect(states.at(-1)).toEqual({ status: "error", error: failure });

    saver.schedule("v2");
    vi.advanceTimersByTime(800);
    expect(save).toHaveBeenLastCalledWith("v2");
  });

  it("retries the failed draft on flush when nothing newer arrived", async () => {
    const { save, pending } = manualSave();
    const { saver } = setup(save);

    saver.schedule("v1");
    vi.advanceTimersByTime(800);
    pending[0]?.reject(new Error("offline"));
    await vi.advanceTimersByTimeAsync(0);

    const flushed = saver.flush();
    await vi.advanceTimersByTimeAsync(0);
    expect(save).toHaveBeenLastCalledWith("v1");
    pending[1]?.resolve();

    await expect(flushed).resolves.toBeUndefined();
  });
});

describe("DraftSaver flush", () => {
  it("saves a pending change at once and resolves when it is saved", async () => {
    const { save, pending } = manualSave();
    const { saver } = setup(save);

    saver.schedule("v1");
    const flushed = saver.flush();
    expect(save).toHaveBeenCalledWith("v1");

    pending[0]?.resolve();
    await expect(flushed).resolves.toBeUndefined();
  });

  it("waits for an in-flight save and then the change queued behind it", async () => {
    const { save, pending } = manualSave();
    const { saver } = setup(save);

    saver.schedule("v1");
    vi.advanceTimersByTime(800);
    saver.schedule("v2");
    const flushed = saver.flush();
    let done = false;
    void flushed.then(() => {
      done = true;
    });

    pending[0]?.resolve();
    await vi.advanceTimersByTimeAsync(0);
    expect(done).toBe(false);
    expect(save).toHaveBeenLastCalledWith("v2");

    pending[1]?.resolve();
    await flushed;
    expect(done).toBe(true);
  });

  it("rejects with the save error when the save fails", async () => {
    const { save, pending } = manualSave();
    const { saver } = setup(save);

    saver.schedule("v1");
    const flushed = saver.flush();
    pending[0]?.reject(new Error("Draft is invalid"));

    await expect(flushed).rejects.toThrow("Draft is invalid");
  });

  it("resolves immediately when nothing is pending", async () => {
    const { save } = manualSave();
    const { saver } = setup(save);

    await expect(saver.flush()).resolves.toBeUndefined();
    expect(save).not.toHaveBeenCalled();
  });
});
