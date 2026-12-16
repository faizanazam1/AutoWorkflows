// Triggers of a Workflow (webhook, schedule, polling, manual). Owner of the module: the node panel
// and settings ticket (05). The fetchers go in `api/triggers.ts`, the hooks and keys here.
//
// Empty on purpose: it exists so that ticket 05 adds a file's contents, not a file to a shared
// directory listing. Keep keys under `triggersKey(workflowId)`.

export function triggersKey(workflowId: string) {
  return ["workflows", workflowId, "triggers"] as const;
}
