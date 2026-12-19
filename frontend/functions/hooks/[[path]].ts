// Pages Function: forwards every /hooks request to the Render service (edge/proxy.ts).
import { type PagesContext, proxyToApi } from "../../edge/proxy";

export const onRequest = ({ request, env }: PagesContext): Promise<Response> =>
  proxyToApi(request, env);
