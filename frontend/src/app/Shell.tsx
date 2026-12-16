/**
 * The app shell: a sidebar and the main area. There is no sign-in, account menu or Workspace
 * picker: the app runs on the user's own machine. The sidebar shrinks to an icon rail inside the
 * editor, which needs the width.
 */
import {
  AlertOctagon,
  KeyRound,
  type LucideIcon,
  Play,
  Settings,
  ShieldCheck,
  Workflow,
  Zap,
} from "lucide-react";
import { matchPath, NavLink, Outlet, useLocation } from "react-router";
import { ThemeToggle } from "../components/ThemeToggle";
import { Hint } from "../components/ui/tooltip";
import { cn } from "../lib/cn";

export interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
}

/** The sidebar, in order. The route table (routes.tsx) has a page for every entry. */
export const NAV: NavItem[] = [
  { to: "/workflows", label: "Workflows", icon: Workflow },
  { to: "/runs", label: "Runs", icon: Play },
  { to: "/approvals", label: "Approvals", icon: ShieldCheck },
  { to: "/failed-runs", label: "Failed runs", icon: AlertOctagon },
  { to: "/credentials", label: "Credentials", icon: KeyRound },
  { to: "/settings", label: "Settings", icon: Settings },
];

function NavEntry({ item, compact }: { item: NavItem; compact: boolean }) {
  const Icon = item.icon;
  const link = (
    <NavLink
      to={item.to}
      aria-label={compact ? item.label : undefined}
      className={({ isActive }) =>
        cn(
          "group relative flex h-9 items-center gap-3 rounded-md text-sm font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground",
          compact ? "w-9 justify-center" : "px-3",
          isActive && "bg-accent text-foreground",
        )
      }
    >
      {({ isActive }) => (
        <>
          {isActive && (
            <span className="absolute top-2 bottom-2 -left-2 w-0.5 rounded-full bg-primary" />
          )}
          <Icon className="size-4 shrink-0" />
          {!compact && item.label}
        </>
      )}
    </NavLink>
  );
  return compact ? (
    <Hint label={item.label} side="right">
      {link}
    </Hint>
  ) : (
    link
  );
}

export function Shell() {
  const { pathname } = useLocation();
  const inEditor = matchPath("/workflows/:id/edit", pathname) !== null;

  return (
    <div className="flex h-full w-full bg-background text-foreground">
      <aside
        data-slot="sidebar"
        className={cn(
          "flex shrink-0 flex-col border-r border-border bg-sidebar py-4 transition-[width]",
          inEditor ? "w-14 items-center px-2" : "w-56 px-3",
        )}
      >
        <div
          className={cn(
            "mb-6 flex items-center gap-2.5",
            inEditor ? "justify-center" : "px-2",
          )}
        >
          <span className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-primary text-primary-foreground shadow-sm">
            <Zap className="size-4" />
          </span>
          {!inEditor && (
            <span className="text-[15px] font-semibold tracking-tight">
              AutoWorkflows
            </span>
          )}
        </div>

        <nav aria-label="Main" className="flex flex-col gap-1">
          {NAV.map((item) => (
            <NavEntry key={item.to} item={item} compact={inEditor} />
          ))}
        </nav>

        <div className="mt-auto">
          <ThemeToggle compact={inEditor} />
        </div>
      </aside>

      <main
        className={cn(
          "min-w-0 flex-1",
          inEditor ? "overflow-hidden" : "overflow-y-auto",
        )}
      >
        <Outlet />
      </main>
    </div>
  );
}
