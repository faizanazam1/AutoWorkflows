/**
 * Typed client for /api/v1, built on openapi-fetch and the schema generated from the backend
 * (schema.d.ts, from openapi.json). Same origin (ADR-0006), so cookies travel with
 * `credentials: "same-origin"`. Every non-GET request gets the `X-Requested-With` header the API
 * requires as its CSRF guard. Problem+json errors become ApiError, and `unwrap` is the one
 * place that turns an openapi-fetch result into data or a thrown error.
 */
import createClient, { type Middleware } from "openapi-fetch";
import type { paths } from "./schema";

export interface ValidationIssue {
  path: string;
  code: string;
  message: string;
  node_key?: string;
  edge_id?: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly title: string;
  readonly detail: string | undefined;
  readonly errors: ValidationIssue[];

  constructor(init: {
    status: number;
    code: string;
    title: string;
    detail?: string;
    errors?: ValidationIssue[];
  }) {
    super(init.title);
    this.name = "ApiError";
    this.status = init.status;
    this.code = init.code;
    this.title = init.title;
    this.detail = init.detail;
    this.errors = init.errors ?? [];
  }
}

/** Turns anything thrown by a request into an ApiError, so callers can read `.title`. */
export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  const message =
    error instanceof Error ? error.message : "Something went wrong";
  return new ApiError({ status: 0, code: "unknown", title: message });
}

// Set by the app (app/Root.tsx): called when a request gets a 401 with code "unauthenticated",
// meaning the session is gone. Login's 401 "invalid_credentials" is not that, so it is ignored.
let unauthenticatedHandler: (() => void) | null = null;

export function setUnauthenticatedHandler(handler: (() => void) | null): void {
  unauthenticatedHandler = handler;
}

const csrfHeader: Middleware = {
  onRequest({ request }) {
    if (request.method !== "GET") {
      request.headers.set("X-Requested-With", "fetch");
    }
    return request;
  },
};

// openapi-fetch needs an absolute base when it builds a Request. The page's own origin keeps
// every call same-origin. The fetch wrapper looks up globalThis.fetch per call, so tests can stub it.
export const api = createClient<paths>({
  baseUrl:
    typeof location !== "undefined" ? location.origin : "http://localhost",
  credentials: "same-origin",
  fetch: (request: Request) => globalThis.fetch(request),
});
api.use(csrfHeader);

type Result = { data?: unknown; error?: unknown; response: Response };

/**
 * Resolves an openapi-fetch call to its data, or throws an ApiError. A 204 resolves to
 * undefined. The data is typed by the caller because some routes return an untyped dict.
 */
export async function unwrap<T>(pending: Promise<Result>): Promise<T> {
  let result: Result;
  try {
    result = await pending;
  } catch {
    throw new ApiError({
      status: 0,
      code: "network_error",
      title: "Could not reach the server. Check your connection and try again.",
    });
  }
  const { data, error, response } = result;
  if (error !== undefined || !response.ok) {
    const failure = toProblem(response, error);
    if (failure.code === "unauthenticated") {
      unauthenticatedHandler?.();
    }
    throw failure;
  }
  return data as T;
}

function toProblem(response: Response, body: unknown): ApiError {
  const fallback = new ApiError({
    status: response.status,
    code: "http_error",
    title: `Request failed with status ${response.status}`,
  });
  if (!isRecord(body) || typeof body.title !== "string") return fallback;
  return new ApiError({
    status: response.status,
    code: typeof body.code === "string" ? body.code : "http_error",
    title: body.title,
    detail: typeof body.detail === "string" ? body.detail : undefined,
    errors: Array.isArray(body.errors)
      ? (body.errors as ValidationIssue[])
      : undefined,
  });
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}
