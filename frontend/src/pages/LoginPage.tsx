import { type FormEvent, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { toApiError } from "../api/client";
import { useGuest, useLogin } from "../api/queries";
import { safeNext } from "./safeNext";

export function LoginPage() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"));
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const login = useLogin();
  const guest = useGuest();
  const busy = login.isPending || guest.isPending;

  function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    login.mutate(
      { email, password },
      {
        onSuccess: () => navigate(next, { replace: true }),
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
      <h1>Log in</h1>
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
          Password
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <button type="submit" disabled={busy}>
          Log in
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
        <Link to="/reset-password">Forgot your password?</Link>
        <Link to="/signup">Create an account</Link>
      </p>
    </section>
  );
}
