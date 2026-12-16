import { useQuery } from "@tanstack/react-query";
import { listNodeTypes } from "../nodeTypes";

export const nodeTypesKey = ["node-types"] as const;

/** The Node catalog. It only changes when the server is deployed, so it is kept for the session. */
export function useNodeTypesQuery() {
  return useQuery({
    queryKey: nodeTypesKey,
    queryFn: listNodeTypes,
    staleTime: Number.POSITIVE_INFINITY,
  });
}
