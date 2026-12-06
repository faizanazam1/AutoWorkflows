import { afterEach, describe, expect, it, vi } from "vitest";
import { jsonResponse, problemResponse, stubFetch } from "../test/fetchStub";
import { ApiError, api, setUnauthenticatedHandler, unwrap } from "./client";

afterEach(() => {
  vi.unstubAllGlobals();
  setUnauthenticatedHandler(null);
});

describe("api client", () => {
  it("sends the CSRF header on mutations and not on GET", async () => {
    const calls = stubFetch({
      "GET /api/v1/workflows": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
      "POST /api/v1/workflows": () => jsonResponse(201, { id: "w1" }),
    });

    await unwrap(api.GET("/api/v1/workflows"));
    await unwrap(api.POST("/api/v1/workflows", { body: { name: "Hello" } }));

    expect(calls[0]?.headers.get("X-Requested-With")).toBeNull();
    expect(calls[1]?.headers.get("X-Requested-With")).toBe("fetch");
    expect(calls[1]?.body).toEqual({ name: "Hello" });
  });

  it("sends cookies same-origin to the versioned API path", async () => {
    const calls = stubFetch({
      "GET /api/v1/auth/me": () => jsonResponse(200, {}),
    });

    await unwrap(api.GET("/api/v1/auth/me"));

    expect(calls[0]?.credentials).toBe("same-origin");
    expect(new URL(calls[0]?.url ?? "").pathname).toBe("/api/v1/auth/me");
    expect(new URL(calls[0]?.url ?? "").origin).toBe(location.origin);
  });

  it("resolves to undefined for a 204", async () => {
    stubFetch({
      "POST /api/v1/auth/logout": () => new Response(null, { status: 204 }),
    });

    await expect(
      unwrap(api.POST("/api/v1/auth/logout")),
    ).resolves.toBeUndefined();
  });

  it("turns a problem+json body into a typed ApiError", async () => {
    stubFetch({
      "POST /api/v1/workflows": () =>
        problemResponse(422, "graph_invalid", "The workflow draft is invalid", {
          errors: [{ path: "/nodes/0", code: "unknown_type", message: "nope" }],
        }),
    });

    const error = await unwrap(
      api.POST("/api/v1/workflows", { body: { name: "x" } }),
    ).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 422,
      code: "graph_invalid",
      title: "The workflow draft is invalid",
      errors: [{ path: "/nodes/0", code: "unknown_type", message: "nope" }],
    });
  });

  it("falls back to a generic ApiError when the body is not a problem", async () => {
    stubFetch({
      "GET /api/v1/workflows": () =>
        new Response("<html>oops</html>", { status: 500 }),
    });

    const error = await unwrap(api.GET("/api/v1/workflows")).catch(
      (e: unknown) => e,
    );

    expect(error).toMatchObject({ status: 500, code: "http_error" });
  });

  it("reports an unreachable server as a network_error", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("Failed to fetch");
      }),
    );

    const error = await unwrap(api.GET("/api/v1/workflows")).catch(
      (e: unknown) => e,
    );

    expect(error).toMatchObject({ status: 0, code: "network_error" });
  });

  it("calls the unauthenticated handler for a 401 unauthenticated", async () => {
    stubFetch({
      "GET /api/v1/auth/me": () =>
        problemResponse(401, "unauthenticated", "Authentication required"),
    });
    const handler = vi.fn();
    setUnauthenticatedHandler(handler);

    await unwrap(api.GET("/api/v1/auth/me")).catch(() => undefined);

    expect(handler).toHaveBeenCalledOnce();
  });

  it("does not call the unauthenticated handler for a failed login", async () => {
    stubFetch({
      "POST /api/v1/auth/login": () =>
        problemResponse(
          401,
          "invalid_credentials",
          "Email or password is incorrect",
        ),
    });
    const handler = vi.fn();
    setUnauthenticatedHandler(handler);

    const error = await unwrap(
      api.POST("/api/v1/auth/login", { body: { email: "a", password: "b" } }),
    ).catch((e: unknown) => e);

    expect(error).toMatchObject({ code: "invalid_credentials" });
    expect(handler).not.toHaveBeenCalled();
  });
});
