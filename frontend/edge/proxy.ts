/**
 * The hosted preview's forwarder (ADR-0016, docs/deploy.md). Cloudflare Pages serves the SPA, and
 * the Pages Functions in functions/api and functions/hooks hand every /api and /hooks request to
 * this function, which forwards it to the Render service with the shared proxy secret. The
 * browser stays on one origin (ADR-0006): no CORS, and the live Run stream is passed through as it
 * arrives.
 *
 * Every request header is copied, including Cf-Access-Jwt-Assertion, the signed token Cloudflare
 * Access adds after sign-in. The API checks it and gives each email its own Workspace (ADR-0017).
 */

export interface ProxyEnv {
  /** The Render service's origin, e.g. https://autoworkflows.onrender.com */
  AW_API_ORIGIN?: string;
  /** The same value as the Render service's AW_PROXY_SECRET. */
  AW_PROXY_SECRET?: string;
}

export const SECRET_HEADER = "X-AW-Proxy-Secret";

export async function proxyToApi(
  request: Request,
  env: ProxyEnv,
): Promise<Response> {
  if (!env.AW_API_ORIGIN || !env.AW_PROXY_SECRET) {
    return new Response(
      "AW_API_ORIGIN and AW_PROXY_SECRET must be set on the Pages project",
      {
        status: 500,
      },
    );
  }
  const incoming = new URL(request.url);
  const target = new URL(
    incoming.pathname + incoming.search,
    env.AW_API_ORIGIN,
  );
  const headers = new Headers(request.headers);
  headers.delete("host");
  headers.set(SECRET_HEADER, env.AW_PROXY_SECRET);
  const hasBody = request.method !== "GET" && request.method !== "HEAD";
  return fetch(target, {
    method: request.method,
    headers,
    body: hasBody ? request.body : null,
    redirect: "manual",
  });
}

/** The shape of a Pages Function's context that the forwarder uses. */
export interface PagesContext {
  request: Request;
  env: ProxyEnv;
}
