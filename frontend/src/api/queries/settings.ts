// Workspace settings (Error workflow, retention) and the system endpoint (version and health).
// Owner of the module: the node panel and settings ticket (05). The fetchers go in
// `api/settings.ts`, the hooks and keys here.
//
// Empty on purpose: see queries/triggers.ts.

export const settingsKey = ["settings"] as const;
export const systemKey = ["system"] as const;
