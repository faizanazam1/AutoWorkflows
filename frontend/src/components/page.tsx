import { AlertCircle, Loader2 } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";
import { cn } from "../lib/cn";

/** The padded, centred column every ordinary page sits in. The editor does not use it. */
export function Page({ className, ...props }: ComponentProps<"section">) {
  return (
    <section
      className={cn("mx-auto w-full max-w-6xl px-8 py-8", className)}
      {...props}
    />
  );
}

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="mb-6 flex items-start justify-between gap-4">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {description && (
          <p className="mt-1 text-sm text-muted-foreground">{description}</p>
        )}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </header>
  );
}

/** A failure message for a page or a form. `role="alert"` so assistive tech announces it. */
export function ErrorNote({ children }: { children: ReactNode }) {
  return (
    <p
      role="alert"
      className="mb-4 flex items-center gap-2 rounded-lg border border-danger/30 bg-danger/10 px-3 py-2 text-sm text-danger"
    >
      <AlertCircle className="size-4 shrink-0" />
      {children}
    </p>
  );
}

export function LoadingNote({ children }: { children: ReactNode }) {
  return (
    <p className="flex items-center gap-2 py-6 text-sm text-muted-foreground">
      <Loader2 className="size-4 animate-spin-slow" />
      {children}
    </p>
  );
}

/** A bordered table shell. Pass a plain <table> with `thead` and `tbody` as children. */
export function DataTable({ className, ...props }: ComponentProps<"table">) {
  return (
    <div className="overflow-hidden rounded-xl border border-border bg-card">
      <table
        className={cn(
          "w-full border-collapse text-left text-sm [&_td]:border-t [&_td]:border-border [&_td]:px-4 [&_td]:py-3 [&_th]:px-4 [&_th]:py-2.5 [&_th]:text-xs [&_th]:font-medium [&_th]:text-muted-foreground [&_tr:hover_td]:bg-accent/40",
          className,
        )}
        {...props}
      />
    </div>
  );
}
