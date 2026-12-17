import {
  Archive,
  Copy,
  Download,
  History,
  MoreHorizontal,
  Pencil,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { Link } from "react-router";
import { Button } from "../components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "../components/ui/popover";
import { cn } from "../lib/cn";

/**
 * The row's "more" menu: Open, Duplicate, Export, Versions and Archive. Archive is last and
 * red, and the parent asks for confirmation before it runs.
 */
export function RowMenu({
  name,
  editorHref,
  versionsHref,
  onDuplicate,
  onExport,
  onArchive,
}: {
  name: string;
  editorHref: string;
  versionsHref: string;
  onDuplicate: () => void;
  onExport: () => void;
  onArchive: () => void;
}) {
  const [open, setOpen] = useState(false);
  // Closing before the action keeps focus from returning to a row that may have moved.
  const then = (action: () => void) => () => {
    setOpen(false);
    action();
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label={`Actions for ${name}`}
          aria-haspopup="menu"
          aria-expanded={open}
        >
          <MoreHorizontal />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-48 p-1" role="menu">
        <MenuLink
          to={editorHref}
          icon={<Pencil />}
          onSelect={() => setOpen(false)}
        >
          Open
        </MenuLink>
        <MenuButton icon={<Copy />} onSelect={then(onDuplicate)}>
          Duplicate
        </MenuButton>
        <MenuButton icon={<Download />} onSelect={then(onExport)}>
          Export
        </MenuButton>
        <MenuLink
          to={versionsHref}
          icon={<History />}
          onSelect={() => setOpen(false)}
        >
          Versions
        </MenuLink>
        <hr className="my-1 border-border" />
        <MenuButton icon={<Archive />} tone="danger" onSelect={then(onArchive)}>
          Archive
        </MenuButton>
      </PopoverContent>
    </Popover>
  );
}

const ITEM =
  "flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-sm text-foreground transition-colors hover:bg-accent focus-visible:bg-accent focus-visible:outline-none";

function MenuButton({
  icon,
  tone,
  onSelect,
  children,
}: {
  icon: ReactNode;
  tone?: "danger";
  onSelect: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      className={cn(ITEM, tone === "danger" && "text-danger")}
      onClick={onSelect}
    >
      <span className="[&_svg]:size-3.5">{icon}</span>
      {children}
    </button>
  );
}

function MenuLink({
  to,
  icon,
  onSelect,
  children,
}: {
  to: string;
  icon: ReactNode;
  onSelect: () => void;
  children: ReactNode;
}) {
  return (
    <Link to={to} role="menuitem" className={ITEM} onClick={onSelect}>
      <span className="[&_svg]:size-3.5">{icon}</span>
      {children}
    </Link>
  );
}
