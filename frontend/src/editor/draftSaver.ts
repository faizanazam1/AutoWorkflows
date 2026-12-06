/**
 * Autosave for the editor (spec "Draft and Publish", story 15).
 *
 * Each change to the canvas is scheduled here. After a quiet period (800 ms by default) the
 * latest draft is saved. Saves never overlap: a change made while one is in flight waits, and
 * all the changes made during it are coalesced into one follow-up save of the newest draft.
 *
 * A failed save keeps the draft. Nothing is retried on a timer; the next change or `flush`
 * tries again. `flush` saves at once and is what publish calls first, because publish reads
 * the stored Draft, not the one on screen.
 *
 * This class knows nothing about React or HTTP. The editor passes `save` and listens to
 * `onState`.
 */

export type SaveState =
  | { status: "idle" }
  | { status: "pending" }
  | { status: "saving" }
  | { status: "saved" }
  | { status: "error"; error: unknown };

export interface DraftSaverOptions<T> {
  save: (draft: T) => Promise<void>;
  onState?: (state: SaveState) => void;
  delayMs?: number;
}

export const AUTOSAVE_DELAY_MS = 800;

export class DraftSaver<T> {
  private readonly save: (draft: T) => Promise<void>;
  private readonly onState: (state: SaveState) => void;
  private readonly delayMs: number;

  /** The newest draft not yet sent. Null when everything has been sent. */
  private latest: { value: T } | null = null;
  /** The loop that sends drafts one after another, or null when idle. */
  private running: Promise<void> | null = null;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private lastError: { error: unknown } | null = null;

  constructor(options: DraftSaverOptions<T>) {
    this.save = options.save;
    this.onState = options.onState ?? (() => undefined);
    this.delayMs = options.delayMs ?? AUTOSAVE_DELAY_MS;
  }

  /** Records a change. The draft is saved once the changes stop for `delayMs`. */
  schedule(draft: T): void {
    this.latest = { value: draft };
    this.lastError = null;
    this.onState({ status: "pending" });
    this.clearTimer();
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.drain();
    }, this.delayMs);
  }

  /**
   * Saves whatever is pending now and waits for it. Resolves when the stored Draft matches the
   * last change. Rejects with the save error if that save fails.
   */
  async flush(): Promise<void> {
    this.clearTimer();
    if (this.latest !== null || this.running !== null) {
      await this.drain();
    }
    if (this.lastError !== null) {
      throw this.lastError.error;
    }
  }

  /** Sends drafts until none is pending. Joins a loop that is already running. */
  private drain(): Promise<void> {
    if (this.running !== null) return this.running;
    this.running = this.sendUntilSettled().finally(() => {
      this.running = null;
    });
    return this.running;
  }

  private async sendUntilSettled(): Promise<void> {
    while (this.latest !== null) {
      const snapshot = this.latest;
      this.latest = null;
      this.onState({ status: "saving" });
      try {
        await this.save(snapshot.value);
        this.lastError = null;
      } catch (error) {
        // Keep the draft unless a newer one already replaced it, so flush can try it again.
        if (this.latest === null) this.latest = snapshot;
        this.lastError = { error };
        this.onState({ status: "error", error });
        return;
      }
      if (this.latest === null) {
        this.onState({ status: "saved" });
      }
    }
  }

  private clearTimer(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
  }
}
