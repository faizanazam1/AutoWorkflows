import type { Trigger } from "../../api/triggers";
import { describeCron, parseCron } from "./cron";

/** The kinds as the card and the picker name them; the server calls them webhook, cron and poll. */
export type CardKind = "webhook" | "schedule" | "polling" | "manual";

export function cardKindOf(kind: Trigger["kind"]): Exclude<CardKind, "manual"> {
  return kind === "cron" ? "schedule" : kind === "poll" ? "polling" : "webhook";
}

/** The token is the last segment of the webhook URL. */
function tokenOf(url: string): string {
  return url.split("/").filter(Boolean).at(-1) ?? "";
}

/** `/hooks/Ab3x...`: the path of a webhook without its whole token. */
export function webhookPath(url: string | null): string {
  if (url === null) return "/hooks/...";
  return `/hooks/${tokenOf(url).slice(0, 4)}...`;
}

/** The URL with its token hidden, for display when the token is not to be shown. */
export function maskedWebhookUrl(url: string): string {
  const token = tokenOf(url);
  return token === ""
    ? url
    : url.replace(token, `${token.slice(0, 4)}${"•".repeat(12)}`);
}

export function scheduleWords(config: Record<string, unknown>): string {
  const expression =
    typeof config.expression === "string" ? config.expression : "";
  try {
    return describeCron(parseCron(expression));
  } catch {
    return expression || "No schedule";
  }
}

/** One line for the card: the webhook path, the cron in words, the poll URL or mailbox. */
export function summaryOf(trigger: Trigger): string {
  if (trigger.kind === "webhook") return webhookPath(trigger.url);
  if (trigger.kind === "cron") return scheduleWords(trigger.config);
  if (trigger.config.source === "imap") {
    const mailbox = trigger.config.mailbox;
    return `Mailbox ${typeof mailbox === "string" ? mailbox : "INBOX"}`;
  }
  const request = trigger.config.request as { url?: unknown } | undefined;
  return typeof request?.url === "string" ? request.url : "No URL";
}

/** A stored reason such as `too_many_failures` as a sentence start. */
export function humanReason(reason: string): string {
  const text = reason.replaceAll("_", " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}
