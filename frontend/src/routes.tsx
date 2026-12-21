/**
 * The final route table. Every screen has its page here already (some are stubs), so no ticket
 * edits this file except to swap its own stub import.
 *
 *   /                           the landing page on the hosted preview; straight to /workflows on
 *                               a local copy, which has no sign-in (pages/LandingPage.tsx)
 *
 *   /workflows                  Workflows (home)       ticket 07
 *   /workflows/:id/edit         the editor             tickets 03-06
 *   /workflows/:id/versions     Version history        ticket 07
 *   /runs, /runs/:runId         Runs                   ticket 06
 *   /approvals                  Approvals              ticket 06
 *   /failed-runs                Failed runs            ticket 06 (the dead-letter queue)
 *   /credentials                Credentials            ticket 05
 *   /settings                   Settings               ticket 05
 */
import { Navigate, type RouteObject } from "react-router";
import { Root } from "./app/Root";
import { Shell } from "./app/Shell";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { CredentialsPage } from "./pages/CredentialsPage";
import { DeadLetterPage } from "./pages/DeadLetterPage";
import { HomeRoute } from "./pages/LandingPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { RunPage } from "./pages/RunPage";
import { RunsPage } from "./pages/RunsPage";
import { SettingsPage } from "./pages/SettingsPage";
import { WorkflowEditorPage } from "./pages/WorkflowEditorPage";
import { WorkflowsPage } from "./pages/WorkflowsPage";
import { WorkflowVersionsPage } from "./pages/WorkflowVersionsPage";

export const routes: RouteObject[] = [
  {
    element: <Root />,
    children: [
      {
        element: <Shell />,
        children: [
          { path: "/workflows", element: <WorkflowsPage /> },
          { path: "/workflows/:id/edit", element: <WorkflowEditorPage /> },
          {
            path: "/workflows/:id/versions",
            element: <WorkflowVersionsPage />,
          },
          { path: "/runs", element: <RunsPage /> },
          { path: "/runs/:runId", element: <RunPage /> },
          { path: "/approvals", element: <ApprovalsPage /> },
          { path: "/failed-runs", element: <DeadLetterPage /> },
          {
            path: "/dead-letter",
            element: <Navigate to="/failed-runs" replace />,
          },
          { path: "/credentials", element: <CredentialsPage /> },
          { path: "/settings", element: <SettingsPage /> },
          { path: "*", element: <NotFoundPage /> },
        ],
      },
      { path: "/", element: <HomeRoute /> },
    ],
  },
];
