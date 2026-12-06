import { useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router";
import { toApiError } from "../api/client";
import {
  useLogout,
  useLogoutEverywhere,
  useResendVerification,
} from "../api/queries";
import { useAccount } from "./RequireAccount";

const NAV = [
  { to: "/workflows", label: "Workflows" },
  { to: "/runs", label: "Runs" },
  { to: "/dead-letter", label: "Dead letter" },
  { to: "/approvals", label: "Approvals" },
  { to: "/credentials", label: "Credentials" },
  { to: "/settings", label: "Settings" },
];

/** Header, nav and the verification prompt, around every signed-in page. */
export function Shell() {
  const { account } = useAccount();
  const navigate = useNavigate();
  const logout = useLogout();
  const logoutEverywhere = useLogoutEverywhere();
  const resend = useResendVerification();
  const [message, setMessage] = useState<string | null>(null);

  const showVerifyPrompt =
    !account.user.is_guest && !account.user.email_verified;

  async function endSession(action: () => Promise<unknown>) {
    try {
      await action();
    } catch {
      // Even if the server call failed, leave this screen: the user asked to log out.
    } finally {
      navigate("/login", { replace: true });
    }
  }

  function resendEmail() {
    setMessage(null);
    resend.mutate(undefined, {
      onSuccess: (result) =>
        setMessage(
          result.verification_sent
            ? "Verification email sent."
            : "Your email is already verified.",
        ),
      onError: (error) => setMessage(toApiError(error).title),
    });
  }

  return (
    <div className="shell">
      <header className="shell-header">
        <span className="brand">AutoWorkflows</span>
        <span className="workspace-name">{account.workspace.name}</span>
        <div className="account-actions">
          <span className="account-email">{account.user.email ?? "Guest"}</span>
          <button
            type="button"
            onClick={() => void endSession(() => logout.mutateAsync())}
          >
            Log out
          </button>
          <button
            type="button"
            onClick={() =>
              void endSession(() => logoutEverywhere.mutateAsync())
            }
          >
            Log out everywhere
          </button>
        </div>
      </header>

      <nav className="shell-nav" aria-label="Main">
        {NAV.map((item) => (
          <NavLink key={item.to} to={item.to}>
            {item.label}
          </NavLink>
        ))}
      </nav>

      {showVerifyPrompt && (
        <div className="banner" role="status">
          <span>Check your inbox and open the link to verify your email.</span>
          <button
            type="button"
            onClick={resendEmail}
            disabled={resend.isPending}
          >
            Resend verification email
          </button>
          {message && <span>{message}</span>}
        </div>
      )}

      <main className="shell-main">
        <Outlet />
      </main>
    </div>
  );
}
