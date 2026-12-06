import { QueryClient } from "@tanstack/react-query";
import { ApiError } from "./client";

/**
 * One QueryClient for the app, provided at the root (main.tsx). Only a network failure is
 * retried, once. HTTP errors such as 401 or 409 are answers, so they are not retried.
 */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: (failureCount, error) =>
          error instanceof ApiError && error.status === 0 && failureCount < 1,
      },
    },
  });
}
