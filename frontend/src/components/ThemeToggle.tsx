import { Monitor, Moon, Sun } from "lucide-react";
import { cn } from "../lib/cn";
import { type ThemeChoice, useTheme } from "../theme";
import { Hint } from "./ui/tooltip";

const CHOICES: { value: ThemeChoice; label: string; icon: typeof Sun }[] = [
  { value: "light", label: "Light", icon: Sun },
  { value: "system", label: "System", icon: Monitor },
  { value: "dark", label: "Dark", icon: Moon },
];

/**
 * The theme switch. Expanded: a three-way segmented control. Compact: one button that steps
 * through the choices. Either way the choice is remembered in the browser (src/theme.ts).
 */
export function ThemeToggle({ compact = false }: { compact?: boolean }) {
  const { choice, setChoice } = useTheme();

  if (compact) {
    const index = CHOICES.findIndex((item) => item.value === choice);
    const next = CHOICES[(index + 1) % CHOICES.length] ?? CHOICES[0];
    const current = CHOICES[index] ?? CHOICES[1];
    if (!next || !current) return null;
    const Icon = current.icon;
    return (
      <Hint
        label={`Theme: ${current.label}. Click for ${next.label}.`}
        side="right"
      >
        <button
          type="button"
          aria-label={`Theme: ${current.label}`}
          onClick={() => setChoice(next.value)}
          className="flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
        >
          <Icon className="size-4" />
        </button>
      </Hint>
    );
  }

  return (
    <fieldset
      aria-label="Theme"
      className="flex rounded-lg border border-border bg-background p-0.5"
    >
      {CHOICES.map(({ value, label, icon: Icon }) => {
        const active = choice === value;
        return (
          <Hint key={value} label={label}>
            <button
              type="button"
              aria-pressed={active}
              aria-label={label}
              onClick={() => setChoice(value)}
              className={cn(
                "flex h-7 flex-1 items-center justify-center rounded-md text-muted-foreground transition-colors hover:text-foreground",
                active && "bg-accent text-foreground shadow-sm",
              )}
            >
              <Icon className="size-3.5" />
            </button>
          </Hint>
        );
      })}
    </fieldset>
  );
}
