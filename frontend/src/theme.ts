/**
 * Theme choice: dark, light, or follow the operating system (the default). The choice is kept in
 * localStorage. Dark wins when the system has no preference. The same rule runs in index.html
 * before the first paint, so keep the two in step.
 */
import { useSyncExternalStore } from "react";

export type ThemeChoice = "system" | "dark" | "light";
export type ResolvedTheme = "dark" | "light";

export const THEME_STORAGE_KEY = "aw-theme";

const listeners = new Set<() => void>();

function systemPrefersLight(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-color-scheme: light)").matches
  );
}

export function getThemeChoice(): ThemeChoice {
  try {
    const saved = localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === "dark" || saved === "light") return saved;
  } catch {
    // Storage can be blocked. Follow the system then.
  }
  return "system";
}

export function resolveTheme(choice: ThemeChoice): ResolvedTheme {
  if (choice === "system") return systemPrefersLight() ? "light" : "dark";
  return choice;
}

/** Puts the resolved theme on <html>: the `dark` class and the matching `color-scheme`. */
export function applyTheme(): void {
  const resolved = resolveTheme(getThemeChoice());
  const root = document.documentElement;
  root.classList.toggle("dark", resolved === "dark");
  root.style.colorScheme = resolved;
}

export function setThemeChoice(choice: ThemeChoice): void {
  try {
    if (choice === "system") localStorage.removeItem(THEME_STORAGE_KEY);
    else localStorage.setItem(THEME_STORAGE_KEY, choice);
  } catch {
    // Not remembered, but still applied for this visit.
  }
  applyTheme();
  for (const listener of listeners) listener();
}

/** Applies the theme and follows the operating system while the choice is "system". */
export function initTheme(): void {
  applyTheme();
  if (typeof window.matchMedia !== "function") return;
  window
    .matchMedia("(prefers-color-scheme: light)")
    .addEventListener("change", () => {
      if (getThemeChoice() === "system") {
        applyTheme();
        for (const listener of listeners) listener();
      }
    });
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The theme choice and what it resolves to right now. */
export function useTheme(): {
  choice: ThemeChoice;
  resolved: ResolvedTheme;
  setChoice: (choice: ThemeChoice) => void;
} {
  const choice = useSyncExternalStore(
    subscribe,
    getThemeChoice,
    () => "system" as const,
  );
  const resolved = useSyncExternalStore(
    subscribe,
    () => resolveTheme(getThemeChoice()),
    () => "dark" as const,
  );
  return { choice, resolved, setChoice: setThemeChoice };
}
