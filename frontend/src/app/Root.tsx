import { Outlet } from "react-router";
import { Toaster } from "../components/ui/toast";
import { TooltipProvider } from "../components/ui/tooltip";

/** Top-level layout: the providers every screen shares (tooltips, toasts). */
export function Root() {
  return (
    <TooltipProvider>
      <Outlet />
      <Toaster />
    </TooltipProvider>
  );
}
