import { type FormEvent, useState } from "react";
import { Link, useNavigate } from "react-router";
import { toApiError } from "../api/client";
import { useGuest, useSignup } from "../api/queries";

export function SignupPage() {
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const signup = useSignup();
  const guest = useGuest();
  const busy = signup.isPending || guest.isPending;

  function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    // The API signs the new account in. The shell then asks for email verification.
    signup.mutate(
      { email, password },
      {
        onSuccess: () => navigate("/workflows", { replace: true }),
        onError: (caught) => setError(toApiError(caught).title),
      },
    );
  }

  function tryDemo() {
    setError(null);
    guest.mutate(undefined, {
      onSuccess: () => navigate("/workflows", { replace: true }),
      onError: (caught) => setError(toApiError(caught).title),
    });
  }

  return (
    <section className="auth-card">
      <h1>Create your account</h1>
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
        <label>
          Password (at least 10 characters)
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
          Sign up
        </button>
      </form>
      <button
        type="button"
        className="secondary"
        onClick={tryDemo}
        disabled={busy}
      >
        Try the demo
      </button>
      <p className="auth-links">
        <Link to="/login">Already have an account? Log in</Link>
      </p>
    </section>
  );
}
