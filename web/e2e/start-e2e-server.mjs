import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const e2eHome = path.join(os.tmpdir(), "orriven-playwright-home");
fs.rmSync(e2eHome, { recursive: true, force: true });
fs.mkdirSync(e2eHome, { recursive: true });

const env = { ...process.env, ORRIVEN_HOME: e2eHome };
for (const key of Object.keys(env)) {
  if (
    key.endsWith("_API_KEY") ||
    key.endsWith("_API_BASE") ||
    key === "GITHUB_TOKEN" ||
    key === "GH_TOKEN" ||
    key === "HF_TOKEN"
  ) {
    delete env[key];
  }
}

const child = spawn(
  "uv",
  [
    "run",
    "--project",
    "..",
    "orriven",
    "dashboard",
    "--host",
    "127.0.0.1",
    "--port",
    "7421",
  ],
  {
    stdio: "inherit",
    env,
  }
);

const shutdown = (signal) => {
  if (!child.killed) {
    child.kill(signal);
  }
};

process.on("SIGINT", () => shutdown("SIGINT"));
process.on("SIGTERM", () => shutdown("SIGTERM"));

child.on("exit", (code) => {
  process.exit(code ?? 0);
});
