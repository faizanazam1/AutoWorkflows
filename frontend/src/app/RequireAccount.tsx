import { useQueryClient } from "@tanstack/react-query";
import { createContext, useContext } from "react";
import { Outlet } from "react-router";
import { toApiError } from "../api/client";
import { accountKey, useAccountQuery } from "../api/queries";
import type { Account } from "../api/types";

interface AccountState {
  account: Account;
  /** Re-read /auth/me, e.g. after the email is verified. */
  refresh: () => Promise<void>;
}

const AccountContext = createContext<AccountState | null>(null);

export function useAccount(): AccountState {
  const value = useContext(AccountContext);
  if (value === null) {
    throw new Error("useAccount must be used inside RequireAccount");
  }
  return value;
}

/**
 * Gate for the signed-in part of the app. The account comes from the cached `me` query. An
 * expired session (401 unauthenticated) is redirected to log in by the root handler in
 * app/Root.tsx, so this only shows a waiting state for that case.
 */
export function RequireAccount() {
  const me = useAccountQuery();
  const queryClient = useQueryClient();

  if (me.data === undefined) {
    const error = me.error === null ? null : toApiError(me.error);
    if (error === null || error.code === "unauthenticated") {
      return <p className="page-status">Loading…</p>;
    }
    return (
      <div className="page-status" role="alert">
        <p>{error.title}</p>
        <button type="button" onClick={() => void me.refetch()}>
          Try again
        </button>
      </div>
    );
  }

  const state: AccountState = {
    account: me.data,
    refresh: async () => {
      await queryClient.invalidateQueries({ queryKey: accountKey });
    },
  };
  return (
    <AccountContext.Provider value={state}>
      <Outlet />
    </AccountContext.Provider>
  );
}
