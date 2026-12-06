import { type FormEvent, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { confirmPasswordReset, requestPasswordReset } from "../api/auth";
import { toApiError } from "../api/client";

/**
 * Without a `?token=` this asks for the email address. With one (from the emailed link, valid
 * 30 minutes and single-use) it sets the new password.
 */
export function ResetPasswordPage() {
  const [params] = useSearchParams();
  const token = params.get("token");
  return token === null ? <RequestReset /> : <ConfirmReset token={token} />;
}

function RequestReset() {
  const [email, setEmail] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      // The server gives the same answer whether or not the email has an account.
      const result = await requestPasswordReset(email);
      setMessage(result.status);
    } catch (caught) {
      setError(toApiError(caught).title);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="auth-card">
      <h1>Reset your password</h1>
      <form onSubmit={submit}>
        <label>
          Email
          <input
            type="email"
            autoComplete="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <button type="submit" disabled={busy}>
          Send reset link
        </button>
      </form>
      {message && <p>{message}</p>}
      <p className="auth-links">
        <Link to="/login">Back to log in</Link>
      </p>
    </section>
  );
}

function ConfirmReset({ token }: { token: string }) {
  const [password, setPassword] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await confirmPasswordReset(token, password);
      setDone(true);
    } catch (caught) {
      setError(toApiError(caught).title);
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <section className="auth-card">
        <h1>Reset your password</h1>
        <p>Your password has been changed.</p>
        <p>Every session was signed out, so log in with the new password.</p>
        <p className="auth-links">
          <Link to="/login">Log in</Link>
        </p>
      </section>
    );
  }

  return (
    <section className="auth-card">
      <h1>Choose a new password</h1>
      <form onSubmit={submit}>
        <label>
          New password
          <input
            type="password"
            autoComplete="new-password"
            minLength={10}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <button type="submit" disabled={busy}>
          Set new password
        </button>
      </form>
    </section>
  );
}
