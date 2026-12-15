import { existsSync } from "node:fs";
import { spawn } from "node:child_process";
import path from "node:path";

const port = process.env.PORT || "4000";
const standaloneServer = path.resolve(process.cwd(), ".next/standalone/server.js");

const child = existsSync(standaloneServer)
  ? spawn(process.execPath, [standaloneServer], {
      stdio: "inherit",
      env: { ...process.env, PORT: port },
    })
  : spawn(
      process.execPath,
      [path.resolve(process.cwd(), "node_modules/next/dist/bin/next"), "start", "-H", "0.0.0.0", "-p", port],
      {
        stdio: "inherit",
        env: { ...process.env, PORT: port },
      },
    );

child.on("exit", (code, signal) => {
  if (signal) {
    process.kill(process.pid, signal);
  } else {
    process.exit(code ?? 0);
  }
});
