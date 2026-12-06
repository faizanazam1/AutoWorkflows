import { api, unwrap } from "./client";
import type { NodeTypeInfo } from "./types";

/** The Node types the server knows, with their ports and config schema. */
export const listNodeTypes = () =>
  unwrap<NodeTypeInfo[]>(api.GET("/api/v1/node-types"));
