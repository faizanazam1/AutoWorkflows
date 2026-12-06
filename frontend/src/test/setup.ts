import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// Vitest does not auto-clean rendered trees (no globals), so unmount after every test here.
afterEach(() => {
  cleanup();
});
