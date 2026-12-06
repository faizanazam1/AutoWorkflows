/**
 * A small fetch stub for tests. It sits at the fetch boundary, so the real api client runs
 * unchanged. Handlers are keyed by "METHOD /api/v1/path" (query string ignored). A request
 * with no handler gets a 599 problem, so a missing stub fails the test visibly.
 */
import { vi } from "vitest";

export interface FetchCall {
  method: string;
  url: string;
  headers: Headers;
  credentials: RequestCredentials | undefined;
  body: unknown;
}

export type FetchHandler = (call: FetchCall) => Response | Promise<Response>;

export function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

export function problemResponse(
  status: number,
  code: string,
  title: string,
  extra: Record<string, unknown> = {},
): Response {
  const body = { type: "about:blank", title, status, code, ...extra };
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/problem+json" },
  });
}

/** Accepts both a Request (openapi-fetch passes one) and a plain URL with an init object. */
async function describe(
  input: string | URL | Request,
  init?: RequestInit,
): Promise<FetchCall> {
  if (input instanceof Request) {
    const text = input.method === "GET" ? "" : await input.text();
    return {
      method: input.method.toUpperCase(),
      url: input.url,
      headers: input.headers,
      credentials: input.credentials,
      body: text === "" ? undefined : JSON.parse(text),
    };
  }
  const raw = init?.body;
  return {
    method: (init?.method ?? "GET").toUpperCase(),
    url: String(input),
    headers: new Headers(init?.headers),
    credentials: init?.credentials,
    body: typeof raw === "string" ? JSON.parse(raw) : undefined,
  };
}

export function stubFetch(handlers: Record<string, FetchHandler>): FetchCall[] {
  const calls: FetchCall[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
      const call = await describe(input, init);
      calls.push(call);
      const path = new URL(call.url, "http://localhost").pathname;
      const handler = handlers[`${call.method} ${path}`];
      if (!handler) {
        return problemResponse(
          599,
          "unmatched_route",
          `No stub for ${call.method} ${path}`,
        );
      }
      return handler(call);
    }),
  );
  return calls;
}
