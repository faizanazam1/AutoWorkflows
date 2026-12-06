import { Navigate, type RouteObject } from "react-router";
import { RequireAccount } from "./app/RequireAccount";
import { Root } from "./app/Root";
import { Shell } from "./app/Shell";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { DeadLetterPage } from "./pages/DeadLetterPage";
import { LoginPage } from "./pages/LoginPage";
import { PlaceholderPage } from "./pages/PlaceholderPage";
import { ResetPasswordPage } from "./pages/ResetPasswordPage";
import { RunPage } from "./pages/RunPage";
import { RunsPage } from "./pages/RunsPage";
import { SignupPage } from "./pages/SignupPage";
import { VerifyEmailPage } from "./pages/VerifyEmailPage";
import { WorkflowEditorPage } from "./pages/WorkflowEditorPage";
import { WorkflowsPage } from "./pages/WorkflowsPage";
import { WorkflowVersionsPage } from "./pages/WorkflowVersionsPage";

export const routes: RouteObject[] = [
  {
    element: <Root />,
    children: [
      { path: "/login", element: <LoginPage /> },
      { path: "/signup", element: <SignupPage /> },
      { path: "/reset-password", element: <ResetPasswordPage /> },
      { path: "/verify-email", element: <VerifyEmailPage /> },
      {
        element: <RequireAccount />,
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
              { path: "/dead-letter", element: <DeadLetterPage /> },
              { path: "/approvals", element: <ApprovalsPage /> },
              {
                path: "/credentials",
                element: <PlaceholderPage title="Credentials" />,
              },
              {
                path: "/settings",
                element: <PlaceholderPage title="Settings" />,
              },
            ],
          },
        ],
      },
      { path: "/", element: <Navigate to="/workflows" replace /> },
      { path: "*", element: <PlaceholderPage title="Page not found" /> },
    ],
  },
];
