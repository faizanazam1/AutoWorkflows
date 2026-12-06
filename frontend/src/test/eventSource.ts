/**
 * A stand-in for the browser's EventSource. Tests read `FakeEventSource.instances` to find the
 * streams a page opened, `emit` named events on one, and `fail` it the way the browser reports a
 * dropped connection: CONNECTING while the browser retries on its own, CLOSED when it gives up.
 */
export class FakeEventSource {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  static instances: FakeEventSource[] = [];

  readonly url: string;
  readyState: number = FakeEventSource.CONNECTING;
  onopen: ((event: Event) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  private readonly listeners = new Map<
    string,
    Set<(event: MessageEvent) => void>
  >();

  constructor(url: string | URL) {
    this.url = String(url);
    FakeEventSource.instances.push(this);
  }

  addEventListener(
    type: string,
    listener: (event: MessageEvent) => void,
  ): void {
    const set = this.listeners.get(type) ?? new Set();
    set.add(listener);
    this.listeners.set(type, set);
  }

  removeEventListener(
    type: string,
    listener: (event: MessageEvent) => void,
  ): void {
    this.listeners.get(type)?.delete(listener);
  }

  close(): void {
    this.readyState = FakeEventSource.CLOSED;
  }

  /** Delivers a named event the way the server frames it: JSON data and the seq as the id. */
  emit(type: string, data: unknown, id?: number): void {
    const event = new MessageEvent(type, {
      data: JSON.stringify(data),
      lastEventId: id === undefined ? "" : String(id),
    });
    for (const listener of this.listeners.get(type) ?? []) listener(event);
  }

  /** The connection is (re)established. */
  open(): void {
    this.readyState = FakeEventSource.OPEN;
    this.onopen?.(new Event("open"));
  }

  /** A dropped connection. `readyState` says whether the browser will retry on its own. */
  fail(readyState: number = FakeEventSource.CLOSED): void {
    this.readyState = readyState;
    const event = new Event("error");
    this.onerror?.(event);
  }

  static reset(): void {
    FakeEventSource.instances = [];
  }
}
