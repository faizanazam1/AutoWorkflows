import { type ChildProcess, spawn } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

/**
 * A local SMTP catcher for the e2e flows (Mailpit needs Docker, which the tests do not use). It
 * runs `support/smtp_catcher.py` with the system Python and writes every received message to a
 * JSON file that `messages()` reads back.
 */
export const CATCHER_PORT = 1025;

export interface CaughtMessage {
  from: string | null;
  to: string[];
  data: string;
  received_at: number;
}

export class SmtpCatcher {
  private child: ChildProcess | null = null;
  private readonly store: string;

  constructor() {
    this.store = join(mkdtempSync(join(tmpdir(), "aw-smtp-")), "messages.json");
  }

  async start(): Promise<void> {
    const script = fileURLToPath(new URL("./smtp_catcher.py", import.meta.url));
    const python = process.env.PYTHON ?? "python3";
    this.child = spawn(
      python,
      ["-I", script, this.store, String(CATCHER_PORT)],
      {
        stdio: ["ignore", "pipe", "pipe"],
      },
    );
    await new Promise<void>((ready, failed) => {
      const child = this.child as ChildProcess;
      let stderr = "";
      child.stderr?.on("data", (chunk: Buffer) => {
        stderr += chunk.toString();
      });
      child.once("exit", (code) =>
        failed(new Error(`smtp catcher exited with ${code}: ${stderr}`)),
      );
      child.stdout?.on("data", (chunk: Buffer) => {
        if (chunk.toString().includes("ready")) ready();
      });
    });
  }

  /** Every message caught so far, oldest first. */
  messages(): CaughtMessage[] {
    return JSON.parse(readFileSync(this.store, "utf-8")) as CaughtMessage[];
  }

  stop(): void {
    this.child?.kill();
    this.child = null;
  }
}
