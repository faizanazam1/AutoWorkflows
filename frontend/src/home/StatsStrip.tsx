import { Link } from "react-router";
import { useOverviewQuery } from "../api/queries/workflows";
import { cn } from "../lib/cn";

/**
 * Runs today, failed Runs today and pending Approvals. Each one links to the page that lists the
 * same things. The numbers come with the overview, so they cost no request of their own.
 */
export function StatsStrip() {
  const overview = useOverviewQuery("");
  const stats = overview.data?.pages[0]?.stats;
  const cards = [
    { label: "Runs today", value: stats?.runs_today, to: "/runs", tone: "" },
    {
      label: "Failed runs today",
      value: stats?.failed_runs_today,
      to: "/failed-runs",
      tone: (stats?.failed_runs_today ?? 0) > 0 ? "text-danger" : "",
    },
    {
      label: "Pending approvals",
      value: stats?.pending_approvals,
      to: "/approvals",
      tone: "",
    },
  ];

  return (
    <section aria-label="Today" className="mb-6">
      <ul className="grid grid-cols-3 gap-3">
        {cards.map((card) => (
          <li key={card.to}>
            <Link
              to={card.to}
              className="flex flex-col gap-1 rounded-xl border border-border bg-card px-4 py-3 transition-colors hover:bg-accent/40"
            >
              <span className="text-xs font-medium text-muted-foreground">
                {card.label}
              </span>
              <span
                className={cn(
                  "text-2xl font-semibold tabular-nums tracking-tight",
                  card.tone,
                )}
              >
                {card.value ?? "—"}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
