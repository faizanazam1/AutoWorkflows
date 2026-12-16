/**
 * The last Run's Step data, for the panel's input and output panes and for Template autocomplete.
 * PLACEHOLDER for ticket 06, which replaces the bodies (keep the names and return types).
 * Until then there is no last Run: the hooks return nothing and the panes show an empty state.
 */
import type { LastRunStep } from "../seams";

const NO_STEPS: Readonly<Record<string, LastRunStep>> = Object.freeze({});

/** The latest Step of every Node that has run, by Node key. Stable (same object) when empty. */
export function useLastRunSteps(): Readonly<Record<string, LastRunStep>> {
  return NO_STEPS;
}

/** The latest Step of one Node, or undefined when it has not run (or `nodeKey` is null). */
export function useLastRunStep(
  nodeKey: string | null,
): LastRunStep | undefined {
  const steps = useLastRunSteps();
  return nodeKey === null ? undefined : steps[nodeKey];
}
