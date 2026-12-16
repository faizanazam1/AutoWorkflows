import { afterEach, describe, expect, it, vi } from "vitest";
import {
  applyTheme,
  getThemeChoice,
  resolveTheme,
  setThemeChoice,
  THEME_STORAGE_KEY,
} from "./theme";

function systemPrefersLight(light: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: light && query.includes("light"),
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    })),
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  document.documentElement.className = "";
  document.documentElement.style.colorScheme = "";
});

describe("theme", () => {
  it("is dark when nothing is chosen and the system has no preference", () => {
    systemPrefersLight(false);
    expect(getThemeChoice()).toBe("system");
    expect(resolveTheme("system")).toBe("dark");
    applyTheme();
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });

  it("follows the operating system until the user chooses", () => {
    systemPrefersLight(true);
    expect(resolveTheme("system")).toBe("light");
    applyTheme();
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });

  it("remembers an explicit choice over the system", () => {
    systemPrefersLight(true);
    setThemeChoice("dark");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(document.documentElement.style.colorScheme).toBe("dark");

    setThemeChoice("system");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBeNull();
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });
});
