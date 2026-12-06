import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { verifyEmail } from "../api/auth";
import { toApiError } from "../api/client";

type Outcome =
  | { status: "pending" }
  | { status: "verified" }
  | { status: "failed"; message: string };

/**
 * Opened from the link in the verification email (`?token=`). Without a token it tells the
 * user to check their inbox.
 */
export function VerifyEmailPage() {
  const [params] = useSearchParams();
  const token = params.get("token");
  const [outcome, setOutcome] = useState<Outcome>({ status: "pending" });
  // The token is single-use. StrictMode runs effects twice, so only the first call may send it.
  const sent = useRef(false);

  useEffect(() => {
    if (token === null || sent.current) return;
    sent.current = true;
    verifyEmail(token).then(
      () => setOutcome({ status: "verified" }),
      (caught: unknown) =>
        setOutcome({ status: "failed", message: toApiError(caught).title }),
    );
  }, [token]);

  if (token === null) {
    return (
      <section className="auth-card">
        <h1>Check your email</h1>
        <p>Open the verification link we sent you. It expires in 48 hours.</p>
        <p className="auth-links">
          <Link to="/workflows">Go to your workflows</Link>
        </p>
      </section>
    );
  }

  return (
    <section className="auth-card">
      <h1>Verify your email</h1>
      {outcome.status === "pending" && <p>Verifying…</p>}
      {outcome.status === "verified" && (
        <>
          <p>Your email is verified.</p>
          <p className="auth-links">
            <Link to="/workflows">Go to your workflows</Link>
          </p>
        </>
      )}
      {outcome.status === "failed" && <p role="alert">{outcome.message}</p>}
    </section>
  );
}
