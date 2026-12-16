import { Toaster as Sonner, toast } from "sonner";
import { useTheme } from "../../theme";

export { toast };

/** Mount once (app/Root.tsx). Call `toast.success(...)` / `toast.error(...)` from anywhere. */
export function Toaster() {
  const { resolved } = useTheme();
  return (
    <Sonner
      theme={resolved}
      position="bottom-right"
      toastOptions={{
        classNames: {
          toast:
            "!bg-popover !text-popover-foreground !border !border-border !shadow-pop !rounded-lg",
          description: "!text-muted-foreground",
        },
      }}
    />
  );
}
