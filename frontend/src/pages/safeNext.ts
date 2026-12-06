const DEFAULT_PAGE = "/workflows";

/**
 * The `next` query value is a path inside this app. Anything else (a full URL, or a
 * protocol-relative "//host" path) falls back to the default page, so a login link cannot
 * bounce the user to another site.
 */
export function safeNext(value: string | null): string {
  if (value === null || !value.startsWith("/") || value.startsWith("//")) {
    return DEFAULT_PAGE;
  }
  return value;
}
