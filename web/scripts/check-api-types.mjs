// Fails when lib/api-types.ts is not what openapi-typescript generates from docs/api/openapi.json.
import { execFileSync } from "node:child_process";
import { readFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const out = join(mkdtempSync(join(tmpdir(), "rl-api-")), "api-types.ts");
execFileSync(process.execPath, ["node_modules/openapi-typescript/bin/cli.js", "../docs/api/openapi.json", "-o", out], { stdio: "ignore" });
if (readFileSync(out, "utf8") !== readFileSync("lib/api-types.ts", "utf8")) {
  console.error("lib/api-types.ts is stale: run npm run api:types");
  process.exit(1);
}
console.log("api types are current");
