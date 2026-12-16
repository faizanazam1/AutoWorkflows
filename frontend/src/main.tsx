import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router";
import { createQueryClient } from "./api/queryClient";
import "./index.css";
import { routes } from "./routes";
import { initTheme } from "./theme";

const container = document.getElementById("root");
if (!container) {
  throw new Error("Missing #root element");
}

initTheme();

// The one QueryClient for the app. Everything below it shares this cache.
const queryClient = createQueryClient();
const router = createBrowserRouter(routes);

createRoot(container).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
);
