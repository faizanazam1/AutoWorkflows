import { api, unwrap } from "./client";
import type { Account, ResetRequestResult } from "./types";

export const getMe = () => unwrap<Account>(api.GET("/api/v1/auth/me"));

export const login = (email: string, password: string) =>
  unwrap<Account>(
    api.POST("/api/v1/auth/login", { body: { email, password } }),
  );

export const signup = (email: string, password: string) =>
  unwrap<Account>(
    api.POST("/api/v1/auth/signup", { body: { email, password } }),
  );

export const createGuest = () =>
  unwrap<Account>(api.POST("/api/v1/auth/guest"));

export const logout = () => unwrap<void>(api.POST("/api/v1/auth/logout"));

export const logoutEverywhere = () =>
  unwrap<void>(api.POST("/api/v1/auth/logout-all"));

export const verifyEmail = (token: string) =>
  unwrap<{ email_verified: boolean }>(
    api.POST("/api/v1/auth/verify-email", { body: { token } }),
  );

export const resendVerification = () =>
  unwrap<{ verification_sent: boolean }>(
    api.POST("/api/v1/auth/resend-verification"),
  );

export const requestPasswordReset = (email: string) =>
  unwrap<ResetRequestResult>(
    api.POST("/api/v1/auth/password-reset/request", { body: { email } }),
  );

export const confirmPasswordReset = (token: string, newPassword: string) =>
  unwrap<{ password_reset: boolean }>(
    api.POST("/api/v1/auth/password-reset/confirm", {
      body: { token, new_password: newPassword },
    }),
  );
