import type { Draft, DraftNode } from "../../api/types";

/** The per-Node settings of the Settings tab (retry and timeout). The Draft stores them on the Node. */
export type NodeSettingsPatch = Partial<Pick<DraftNode, "retry" | "timeout_s">>;

export const DEFAULT_RETRY = {
  max_attempts: 3,
  base_delay_s: 1,
  max_delay_s: 30,
} as const;

/** A copy of the Draft with the Node's settings changed. A null or undefined value removes it. */
export function withNodeSettings(
  draft: Draft,
  key: string,
  patch: NodeSettingsPatch,
): Draft {
  return {
    ...draft,
    nodes: draft.nodes.map((node) => {
      if (node.key !== key) return node;
      const next: DraftNode = { ...node, ...patch };
      if (next.retry == null) delete next.retry;
      if (next.timeout_s == null) delete next.timeout_s;
      return next;
    }),
  };
}
