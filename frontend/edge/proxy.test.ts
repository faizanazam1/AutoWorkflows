import { afterEach, describe, expect, it, vi } from "vitest";
import { proxyToApi, SECRET_HEADER } from "./proxy";

const env = {
  AW_API_ORIGIN: "https://aw.onrender.com",
  AW_PROXY_SECRET: "s3cret",
};

function stubFetch(): ReturnType<typeof vi.fn> {
  const fetchMock = vi.fn(async () => new Response("ok"));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function forwarded(fetchMock: ReturnType<typeof vi.fn>): {
  url: URL;
  init: RequestInit;
} {
  const [url, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
  return { url, init };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("proxyToApi", () => {
  it("forwards the path and query to the Render origin with the secret", async () => {
    const fetchMock = stubFetch();

    await proxyToApi(
      new Request("https://aw.pages.dev/api/v1/runs?limit=5", {
        headers: { "X-Requested-With": "fetch" },
      }),
      env,
    );

    const { url, init } = forwarded(fetchMock);
    expect(url.toString()).toBe("https://aw.onrender.com/api/v1/runs?limit=5");
    const headers = new Headers(init.headers);
    expect(headers.get(SECRET_HEADER)).toBe("s3cret");
    expect(headers.get("X-Requested-With")).toBe("fetch");
    expect(init.method).toBe("GET");
    expect(init.body).toBeNull();
    expect(init.redirect).toBe("manual");
  });

  it("forwards the Cloudflare Access token, which the API checks (ADR-0017)", async () => {
    const fetchMock = stubFetch();

    await proxyToApi(
      new Request("https://aw.pages.dev/api/v1/workflows", {
        headers: { "Cf-Access-Jwt-Assertion": "eyJ.signed.token" },
      }),
      env,
    );

    const headers = new Headers(forwarded(fetchMock).init.headers);
    expect(headers.get("Cf-Access-Jwt-Assertion")).toBe("eyJ.signed.token");
  });

  it("passes a request body through", async () => {
    const fetchMock = stubFetch();

    await proxyToApi(
      new Request("https://aw.pages.dev/hooks/webhook/tok", {
        method: "POST",
        body: '{"a":1}',
      }),
      env,
    );

    const { url, init } = forwarded(fetchMock);
    expect(url.pathname).toBe("/hooks/webhook/tok");
    expect(init.method).toBe("POST");
    expect(init.body).not.toBeNull();
  });

  it("refuses to forward when the Pages project is not configured", async () => {
    const fetchMock = stubFetch();

    const response = await proxyToApi(
      new Request("https://aw.pages.dev/api/v1/runs"),
      {},
    );

    expect(response.status).toBe(500);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
