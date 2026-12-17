import { request as httpRequest } from "node:http";
import { expect, test } from "@playwright/test";

// The Host allowlist (a DNS-rebinding guard): the API answers only to localhost and 127.0.0.1,
// while a webhook intake (`/hooks/<token>`) is exempt because services call it under any name.
// The requests go over raw HTTP so the Host header can be set exactly.

interface Reply {
  status: number;
  body: string;
}

function send(
  baseURL: string,
  path: string,
  options: { method?: string; host?: string; body?: string } = {},
): Promise<Reply> {
  const base = new URL(baseURL);
  const body = options.body ?? "";
  return new Promise((resolve, reject) => {
    const req = httpRequest(
      {
        hostname: base.hostname,
        port: base.port,
        path,
        method: options.method ?? "GET",
        headers: {
          ...(options.host ? { host: options.host } : {}),
          "x-requested-with": "x",
          "content-type": "application/json",
          "content-length": Buffer.byteLength(body),
        },
      },
      (res) => {
        let text = "";
        res.setEncoding("utf-8");
        res.on("data", (chunk: string) => {
          text += chunk;
        });
        res.on("end", () =>
          resolve({ status: res.statusCode ?? 0, body: text }),
        );
      },
    );
    req.on("error", reject);
    req.end(body);
  });
}

test("the API refuses a foreign Host header and answers localhost", async ({
  baseURL,
}) => {
  const base = baseURL ?? "http://localhost:8000";

  const foreign = await send(base, "/api/v1/health", { host: "evil.example" });
  expect(foreign.status).toBe(403);
  expect(foreign.body).toContain("host_not_allowed");

  const foreignWrite = await send(base, "/api/v1/workflows", {
    method: "POST",
    host: "evil.example",
    body: "{}",
  });
  expect(foreignWrite.status).toBe(403);

  const local = await send(base, "/api/v1/health", { host: "localhost" });
  expect(local.status).toBe(200);
});

test("a webhook URL accepts a call under any Host header", async ({
  request,
  baseURL,
}) => {
  const base = baseURL ?? "http://localhost:8000";
  const headers = { "X-Requested-With": "x" };

  // A published, enabled Workflow with a webhook Trigger, made through the API.
  const created = await request.post("/api/v1/starters/hello/workflows", {
    headers,
    data: {},
  });
  expect(created.status()).toBe(201);
  const workflow = (await created.json()) as { id: string };
  const trigger = await request.post(
    `/api/v1/workflows/${workflow.id}/triggers`,
    {
      headers,
      data: { kind: "webhook", config: {} },
    },
  );
  expect(trigger.status()).toBe(201);
  const { url } = (await trigger.json()) as { url: string };
  const path = new URL(url).pathname;
  expect(
    (
      await request.post(`/api/v1/workflows/${workflow.id}/publish`, {
        headers,
        data: {},
      })
    ).status(),
  ).toBe(201);
  expect(
    (
      await request.post(`/api/v1/workflows/${workflow.id}/enable`, { headers })
    ).ok(),
  ).toBe(true);

  for (const host of ["evil.example", "localhost", "tunnel.example:443"]) {
    const reply = await send(base, path, {
      method: "POST",
      host,
      body: JSON.stringify({ name: `from ${host}` }),
    });
    expect(reply.status, `Host ${host}`).toBe(202);
  }
});
