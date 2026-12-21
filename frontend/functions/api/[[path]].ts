// Pages Function: forwards every /api request to the Render service (edge/proxy.ts).
import { type PagesContext, proxyToApi } from "../../edge/proxy";

export const onRequest = ({ request, env }: PagesContext): Promise<Response> =>
  proxyToApi(request, env);
