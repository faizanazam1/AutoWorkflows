// Fails when the committed API types are out of date with the backend.
// It regenerates both files into a temp directory and compares them with the committed copies.
// It compares files rather than git state, so uncommitted regeneration does not confuse it.
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const frontend = join(dirname(fileURLToPath(import.meta.url)), "..");
const repo = join(frontend, "..");
const dir = mkdtempSync(join(tmpdir(), "aw-api-"));

function run(command, args, cwd) {
  const result = spawnSync(command, args, { cwd, stdio: "inherit" });
  if (result.status !== 0) {
    throw new Error(
      `${command} ${args.join(" ")} exited with ${result.status}`,
    );
  }
}

try {
  const freshJson = join(dir, "openapi.json");
  const freshTs = join(dir, "schema.d.ts");
  run(
    "uv",
    ["run", "python", "scripts/export_openapi.py", "--out", freshJson],
    repo,
  );
  run(
    join(frontend, "node_modules", ".bin", "openapi-typescript"),
    [freshJson, "-o", freshTs],
    frontend,
  );

  const pairs = [
    [freshJson, join(frontend, "openapi.json")],
    [freshTs, join(frontend, "src", "api", "schema.d.ts")],
  ];
  const stale = pairs.filter(
    ([fresh, committed]) =>
      readFileSync(fresh, "utf8") !== readFileSync(committed, "utf8"),
  );
  if (stale.length > 0) {
    for (const [, committed] of stale) {
      console.error(`stale: ${committed}`);
    }
    console.error("Run `npm run gen:api` in frontend/ and commit the result.");
    process.exit(1);
  }
  console.log("API types are up to date.");
} finally {
  rmSync(dir, { recursive: true, force: true });
}
