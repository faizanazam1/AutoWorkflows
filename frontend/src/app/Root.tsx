import { useEffect } from "react";
import { Outlet, useLocation, useNavigate } from "react-router";
import { setUnauthenticatedHandler } from "../api/client";

/**
 * Top-level layout. Registers the one place where a 401 "unauthenticated" from any request
 * sends the user to log in, keeping the page they were on as `next`.
 */
export function Root() {
  const navigate = useNavigate();
  const { pathname, search } = useLocation();

  useEffect(() => {
    setUnauthenticatedHandler(() => {
      const next = encodeURIComponent(`${pathname}${search}`);
      navigate(`/login?next=${next}`, { replace: true });
    });
    return () => setUnauthenticatedHandler(null);
  }, [navigate, pathname, search]);

  return <Outlet />;
}
