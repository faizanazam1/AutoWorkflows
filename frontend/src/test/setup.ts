import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";
import { FakeEventSource } from "./eventSource";

// Vitest does not auto-clean rendered trees (no globals), so unmount after every test here.
afterEach(() => {
  cleanup();
});

// Run timelines read Server-Sent Events. jsdom has no EventSource, so every test gets the fake,
// and no stream outlives its test.
globalThis.EventSource = FakeEventSource as unknown as typeof EventSource;
afterEach(() => {
  FakeEventSource.reset();
});

// React Flow measures the canvas with these browser APIs, which jsdom does not provide.
// The stubs report zero sizes and identity transforms, which is enough to render the graph.
if (typeof globalThis.ResizeObserver === "undefined") {
  // Reports each observed element once, on the next microtask, so React Flow measures its nodes.
  class ResizeObserverStub {
    private readonly callback: ResizeObserverCallback;

    constructor(callback: ResizeObserverCallback) {
      this.callback = callback;
    }

    observe(target: Element): void {
      queueMicrotask(() => {
        this.callback(
          [{ target } as unknown as ResizeObserverEntry],
          this as unknown as ResizeObserver,
        );
      });
    }

    unobserve(): void {}
    disconnect(): void {}
  }
  globalThis.ResizeObserver =
    ResizeObserverStub as unknown as typeof ResizeObserver;
}

if (typeof globalThis.DOMMatrixReadOnly === "undefined") {
  class DOMMatrixReadOnlyStub {
    readonly a = 1;
    readonly b = 0;
    readonly c = 0;
    readonly d = 1;
    readonly e = 0;
    readonly f = 0;
    readonly m11 = 1;
    readonly m12 = 0;
    readonly m21 = 0;
    readonly m22 = 1;
    readonly m41 = 0;
    readonly m42 = 0;
  }
  globalThis.DOMMatrixReadOnly =
    DOMMatrixReadOnlyStub as unknown as typeof DOMMatrixReadOnly;
}

// React Flow draws an edge only once both of its nodes have a measured size, and jsdom measures
// everything as zero. Give every element a fixed size so the graph is drawn.
Object.defineProperty(HTMLElement.prototype, "offsetWidth", {
  configurable: true,
  get: () => 160,
});
Object.defineProperty(HTMLElement.prototype, "offsetHeight", {
  configurable: true,
  get: () => 80,
});

// Edge labels are sized with SVG getBBox, which jsdom does not implement.
if (typeof SVGElement !== "undefined" && !("getBBox" in SVGElement.prototype)) {
  Object.defineProperty(SVGElement.prototype, "getBBox", {
    configurable: true,
    value: () => ({ x: 0, y: 0, width: 40, height: 16 }),
  });
}

// Radix primitives (select, popover, dialog) use pointer capture and scrollIntoView, which jsdom
// does not implement.
if (typeof Element !== "undefined") {
  const proto = Element.prototype as unknown as Record<string, unknown>;
  proto.hasPointerCapture ??= () => false;
  proto.setPointerCapture ??= () => undefined;
  proto.releasePointerCapture ??= () => undefined;
  proto.scrollIntoView ??= () => undefined;
}

// jsdom has no matchMedia. Report "no preference", which the theme reads as dark.
if (typeof window !== "undefined" && typeof window.matchMedia !== "function") {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
    addListener: () => undefined,
    removeListener: () => undefined,
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}
