import { Badge } from "./ui/badge";

type Variant =
  | "default"
  | "success"
  | "warning"
  | "info"
  | "danger"
  | "outline";

const RUN_VARIANTS: Record<string, Variant> = {
  queued: "outline",
  running: "info",
  succeeded: "success",
  failed: "danger",
  cancelled: "default",
  waiting: "warning",
  skipped: "default",
  pending: "warning",
};

/** A Run or Step status as a coloured badge. The text carries the meaning, not only the colour. */
export function StatusBadge({ status }: { status: string }) {
  return <Badge variant={RUN_VARIANTS[status] ?? "default"}>{status}</Badge>;
}
